"""Kopien an Paperless übergeben, prüfen, durchsuchen und löschen.

Das Original bleibt immer in der Fallakte. Zustände einer Übergabe:
    wartet     noch nicht gesendet
    gesendet   vielleicht angekommen (schon vor dem Senden gespeichert), Ergebnis offen
    vorhanden  Kopie geprüft: Besitzer, Titel, Feld und Prüfsumme
    abgelehnt  Paperless hat sie sicher abgelehnt
    gesperrt   FEE-Agent darf oder kann sie nicht senden
    unklar     nicht sicher feststellbar; wird weiter geprüft, aber nie erneut gesendet

shortcut: eine Schleife in einem Serverprozess. Bei mehreren wäre eine Sperre in der
Datenbank nötig.
"""
import hashlib
import http.client
import json
import os
import re
import secrets
import socket
import stat
import sys
import threading
import time
import urllib.request
from datetime import datetime
from html import unescape
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode

from . import agent, analysen, db, netconfig, xmlpruefung

ZEIT_S = 20
SENDEN_S = 120
SUCHE_S = 4
STATUS_S = 3
MAX_ANTWORT = 16 * 1024 * 1024
MAX_EINTRAEGE = 200_000
MAX_DATEI = int(os.environ.get("FEE_MAX_UPLOAD_MB", "50")) * 1024 * 1024
# So lange kann eine Datei ohne Bestätigung noch unterwegs sein
KARENZ_S = 3600
VERARBEITUNG_S = 24 * 3600
TAG = 24 * 3600
RE_FEE_ID = re.compile(r"fee-[0-9a-f]{32}")
FERTIG = ("success", "failure", "revoked")

_stand = {"fehler": "", "abgleich_laeuft": False}  # nur für die Anzeige
_wecker, _abgleich_jetzt = threading.Event(), threading.Event()
# Ein hängendes Paperless blockiert nicht alle Anfragen
_suchen, _status = threading.BoundedSemaphore(4), threading.BoundedSemaphore(2)


ANDERES = "Der Zugang gehört zu einem anderen Paperless als bisher"


class PaperlessFehler(RuntimeError):
    """Meldung ohne Geheimnisse. verbunden=False: Es wurde sicher nichts gesendet."""

    def __init__(self, text: str, status: int | None = None, verbunden: bool = True,
                 grund: str = ""):
        super().__init__(text)
        self.status, self.verbunden, self.grund = status, verbunden, grund


class _Sperrgrund(Exception):
    """Diese Datei darf nicht gesendet werden."""


def _protokoll(text: str) -> None:
    print(f"FEE-Agent, Paperless: {text}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------- Zugang und Netz

def zugang() -> dict:
    """Adresse aus der Umgebung, alles andere aus der Datei von paperless-verbinden.sh."""
    url, datei = os.environ.get("FEE_PAPERLESS_URL", ""), os.environ.get("FEE_PAPERLESS_ZUGANG", "")
    if not url or not datei:
        raise PaperlessFehler("Paperless ist nicht eingerichtet")
    if not re.fullmatch(r"https?://[\w.-]+(:\d{1,5})?/?", url, re.A):
        raise PaperlessFehler("FEE_PAPERLESS_URL ist ungültig")
    try:
        with open(datei, "rb") as f:
            d = json.loads(f.read(4096))
        z = {"url": url.rstrip("/"), **{k: d[k] for k in ("token", "nutzer_id", "feld_id", "kennung")}}
    except FileNotFoundError:
        raise PaperlessFehler("Paperless ist nicht eingerichtet") from None
    except (OSError, ValueError, KeyError, TypeError):
        raise PaperlessFehler("Die Zugangsdatei für Paperless ist nicht lesbar") from None
    if not (isinstance(z["token"], str) and re.fullmatch(r"[0-9a-f]{40}", z["token"])
            and isinstance(z["kennung"], str) and re.fullmatch(r"[0-9a-f]{16}", z["kennung"])
            and type(z["nutzer_id"]) is int and type(z["feld_id"]) is int):
        raise PaperlessFehler("Die Zugangsdatei für Paperless ist ungültig")
    return z


_STATUS = {401: "Paperless lehnt den Zugang ab", 403: "Dem Paperless-Zugang fehlen Rechte",
           404: "Paperless kennt diese Anfrage nicht",
           406: "Diese Paperless-Version passt nicht (API 10 nötig)",
           429: "Paperless ist überlastet"}


def _lesen(r, bis: float) -> bytes:
    """Antwort mit Größen- und Gesamtzeitgrenze. timeout gilt sonst nur je Paket."""
    daten = bytearray()
    while block := r.read1(65536):
        daten += block
        if len(daten) > MAX_ANTWORT:
            raise PaperlessFehler("Die Antwort von Paperless ist zu groß")
        if time.monotonic() > bis:
            raise PaperlessFehler("Paperless antwortet zu langsam")
    return bytes(daten)


def _anfrage(z: dict, methode: str, pfad: str, daten: bytes | None = None,
             art: str = "application/json", zeit: float = ZEIT_S) -> bytes:
    kopf = {"Authorization": f"Token {z['token']}", "Accept": "application/json; version=10"}
    if daten is not None:
        kopf["Content-Type"] = art
    req = urllib.request.Request(z["url"] + pfad, data=daten, headers=kopf, method=methode)
    bis = time.monotonic() + zeit
    try:
        with netconfig.http_oeffnen(req, timeout=zeit, proxy=False) as r:
            return _lesen(r, bis)
    except HTTPError as e:
        grund = ""
        if e.code in (400, 413, 415):
            try:
                grund = _kurz(z, _lesen(e, bis)[:2000].decode("utf-8", "replace"))
            except (OSError, http.client.HTTPException, PaperlessFehler):
                pass
        e.close()
        raise PaperlessFehler(_STATUS.get(e.code, f"Paperless meldet Fehler {e.code}"),
                              e.code, grund=grund) from None
    except (OSError, http.client.HTTPException) as e:
        ursache = e.reason if isinstance(e, URLError) else e
        raise PaperlessFehler(
            "Paperless ist nicht erreichbar",
            verbunden=not isinstance(ursache, (ConnectionRefusedError, socket.gaierror))) from None


def _kurz(z: dict, text) -> str:
    """Fremder Text: gekürzt, nur druckbare Zeichen, nie mit dem Token."""
    text = text if isinstance(text, str) else ""
    sauber = " ".join("".join(c if c.isprintable() else " " for c in text[:5000]).split())
    return sauber.replace(z["token"], "…")[:300]


def _json(z: dict, methode: str, pfad: str, **kw):
    try:
        return json.loads(_anfrage(z, methode, pfad, **kw))
    except (ValueError, RecursionError):
        raise PaperlessFehler("Paperless antwortet nicht wie erwartet") from None


def _eintraege(antwort) -> list:
    """results prüfen. Nichts davon ist vertrauenswürdig."""
    liste = antwort.get("results") if isinstance(antwort, dict) else None
    if not isinstance(liste, list) or type(antwort.get("count")) is not int or not all(
            isinstance(e, dict) and type(e.get("id")) is int
            and isinstance(e.get("title", ""), str) for e in liste):
        raise PaperlessFehler("Paperless antwortet nicht wie erwartet")
    return liste


def _alle(z: dict, pfad: str, parameter: dict, groesse: int) -> list:
    """Alle Seiten. Ändert sich die Liste beim Blättern, könnte etwas fehlen: Fehler."""
    out, anzahl = {}, None
    while True:
        antwort = _json(z, "GET", f"{pfad}?" + urlencode(
            {**parameter, "page": len(out) // groesse + 1, "page_size": groesse}))
        liste = _eintraege(antwort)
        neu = {e["id"]: e for e in liste}
        if anzahl is None:
            anzahl = antwort["count"]
        erwartet = min(groesse, anzahl - len(out))
        if antwort["count"] != anzahl or anzahl > MAX_EINTRAEGE or len(liste) != erwartet \
                or len(neu) != len(liste) or neu.keys() & out.keys():
            raise PaperlessFehler("Die Liste in Paperless hat sich gerade geändert")
        out |= neu
        if len(out) == anzahl:
            return [*out.values()]


# ---------------------------------------------------------------- Lage in Paperless

def _feldwert(z: dict, dok: dict) -> str:
    felder = dok.get("custom_fields")
    return next((f["value"] for f in (felder if isinstance(felder, list) else ())
                 if isinstance(f, dict) and f.get("field") == z["feld_id"]
                 and isinstance(f.get("value"), str)), "")


def _papierkorb(z: dict) -> list:
    # Kleine Seiten: Sie enthalten den ganzen Text der Dokumente
    return _alle(z, "/api/trash/", {}, 10)


def _lage(z: dict, e: dict) -> tuple:
    """(Aufgaben, Dokumente, Papierkorb) zu einer FEE-ID.

    Zuerst die Aufgaben: Ist eine schon fertig, muss ihr Dokument danach sichtbar sein.
    Umgekehrt könnte sie zwischen beiden Abfragen fertig werden.
    """
    fee_id = e["fee_id"]
    # Der Dateiname enthält die FEE-ID. So findet sich die Aufgabe auch ohne Antwort.
    aufgaben = _alle(z, "/api/tasks/", {"name": fee_id}, 50)
    if e["task_id"]:
        aufgaben += _alle(z, "/api/tasks/", {"task_id": e["task_id"]}, 50)

    def gehoert_dazu(a):
        eingabe = a.get("input_data")
        name = eingabe.get("filename") if isinstance(eingabe, dict) else None
        return (isinstance(name, str) and name.startswith(fee_id)) or (
            e["task_id"] and a.get("task_id") == e["task_id"])

    felder = {"fields": "id,title,owner,custom_fields", "ordering": "id"}
    docs = _alle(z, "/api/documents/", {"title__iexact": fee_id, **felder}, 50) + _alle(
        z, "/api/documents/",
        {"custom_field_query": json.dumps([z["feld_id"], "exact", fee_id]), **felder}, 50)
    return ([a for a in {a["id"]: a for a in aufgaben}.values() if gehoert_dazu(a)],
            [d for d in {d["id"]: d for d in docs}.values()
             if d.get("title") == fee_id or _feldwert(z, d) == fee_id],
            [d for d in _papierkorb(z) if d.get("title") == fee_id])


def _laeuft(aufgabe: dict) -> bool:
    """False = fertig oder tot: Paperless beendet jede Verarbeitung nach 30 Minuten. Ist eine
    seit über einem Tag „started“, hat ein Absturz sie abgebrochen und sie bleibt so stehen.
    """
    if aufgabe.get("status") in FERTIG:
        return False
    try:
        alter = time.time() - datetime.fromisoformat(aufgabe["date_started"]).timestamp()
    except (KeyError, TypeError, ValueError, OverflowError):
        return True
    return aufgabe.get("status") != "started" or alter <= VERARBEITUNG_S


def _kopie_pruefen(z: dict, dok: dict, u: dict) -> str:
    """Abweichung der Kopie von der Übergabe oder ""."""
    if dok.get("owner") != z["nutzer_id"]:
        return "Der Besitzer der Kopie in Paperless stimmt nicht"
    if dok.get("title") != u["fee_id"]:
        return "Der Titel der Kopie in Paperless wurde geändert"
    if _feldwert(z, dok) != u["fee_id"]:
        return "Das Feld „FEE-ID“ der Kopie in Paperless stimmt nicht"
    meta = _json(z, "GET", f"/api/documents/{dok['id']}/metadata/")
    if not isinstance(meta, dict) or meta.get("original_checksum") != u["sha256"]:
        return "Die Prüfsumme der Kopie in Paperless weicht ab"
    return ""


def verbindung_pruefen(zeit: float = ZEIT_S) -> dict:
    z = zugang()
    feld = _json(z, "GET", f"/api/custom_fields/{z['feld_id']}/", zeit=zeit)
    if not isinstance(feld, dict) or (feld.get("name"), feld.get("data_type")) != ("FEE-ID", "string"):
        raise PaperlessFehler("Das Feld „FEE-ID“ fehlt in Paperless oder hat den falschen Typ")
    if db.paperless()["zugang"] not in ("", z["kennung"]):
        raise PaperlessFehler(ANDERES)
    return z


def erreichbar() -> str:
    """Kurze Abfrage für die Statusseite: Grund der Störung oder "". Ändert nichts."""
    if not _status.acquire(blocking=False):
        return "Paperless antwortet gerade nicht"
    try:
        verbindung_pruefen(STATUS_S)
        return ""
    except PaperlessFehler as e:
        return str(e)
    finally:
        _status.release()


# ---------------------------------------------------------------- Originale

def _oeffnen(ordner: Path, name: str):
    """Original öffnen, ohne irgendwo einer Verknüpfung zu folgen."""
    if not name or Path(name).name != name:
        raise FileNotFoundError(name)
    pfad = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(ordner, pfad | os.O_DIRECTORY)
    try:
        eingang = os.open("eingang", pfad | os.O_DIRECTORY, dir_fd=fd)
        try:
            f = open(os.open(name, pfad | os.O_NONBLOCK, dir_fd=eingang), "rb")
        finally:
            os.close(eingang)
    finally:
        os.close(fd)
    if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
        f.close()
        raise FileNotFoundError(name)
    return f


def _aktiver_ordner(mandate: str) -> Path:
    return agent.mandate_path(mandate) if mandate else agent.kanzlei_ordner()


def _schnappschuss(u: dict) -> bytes | None:
    """Fester Inhalt für Prüfsumme, XML-Prüfung und Senden. None = ändert sich gerade."""
    try:
        with _oeffnen(_aktiver_ordner(u["mandate"]), u["datei"]) as f:
            vorher = os.fstat(f.fileno())
            daten = f.read(MAX_DATEI + 1)
            nachher = os.fstat(f.fileno())
    except OSError:
        raise _Sperrgrund("Das Original fehlt oder ist eine Verknüpfung") from None
    if len(daten) > MAX_DATEI:
        raise _Sperrgrund(f"Die Datei ist größer als {MAX_DATEI // 1024 ** 2} MB")
    if (vorher.st_size, vorher.st_mtime_ns) != (nachher.st_size, nachher.st_mtime_ns) \
            or len(daten) != nachher.st_size:
        return None
    if not daten:
        raise _Sperrgrund("Die Datei ist leer")
    if grund := xmlpruefung.hindernis(u["datei"], daten):
        raise _Sperrgrund(grund)
    return daten


def _original_pruefen(u: dict) -> str:
    ordner = _aktiver_ordner(u["mandate"])
    if not ordner.is_dir():
        archiv = agent.MANDATE_DIR / "_archiv"
        ordner = next((p for p in (archiv.iterdir() if archiv.is_dir() else ())
                       if re.fullmatch(re.escape(u["mandate"]) + r"-\d{10,}", p.name)), ordner)
    try:
        with _oeffnen(ordner, u["datei"]) as f:
            summe = hashlib.file_digest(f, "sha256").hexdigest()
    except OSError:
        return "Das Original fehlt"
    return "" if summe == u["sha256"] else "Das Original wurde nach der Übergabe geändert"


# ---------------------------------------------------------------- Vormerken

def uebergeben(mandate: str, datei: str, nutzer: str = "") -> bool:
    """Original vormerken, gesendet wird im Hintergrund. mandate '' = Kanzlei."""
    with analysen.fall_sperre:  # nicht gleichzeitig archivieren
        if not _aktiver_ordner(mandate).is_dir():
            return False
        neu = db.uebergabe_neu(mandate, datei, "fee-" + secrets.token_hex(16), nutzer)
    _wecker.set()
    return neu


def vormerken(datei: str, ordner: Path) -> None:
    """Neues Original vormerken. Fehler dürfen die Aufnahme nie verhindern."""
    try:
        mandate = "" if ordner == agent.kanzlei_ordner() else ordner.name
        if ordner == _aktiver_ordner(mandate) and db.paperless()["aktiv"]:
            uebergeben(mandate, datei)
    except Exception as e:  # noqa: BLE001
        _protokoll(f"Ein Dokument ließ sich nicht vormerken ({type(e).__name__})")


# ---------------------------------------------------------------- Übergabe

def _formular(z: dict, u: dict, daten: bytes) -> tuple:
    """Neutral: kein Fall- oder Dateiname, nur die Endung bleibt für die Erkennung."""
    endung = Path(u["datei"]).suffix.lower()
    name = u["fee_id"] + (endung if re.fullmatch(r"\.[a-z0-9]{1,8}", endung) else "")
    grenze = "fee" + secrets.token_hex(16)
    teile = [f'--{grenze}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in (
        ("title", u["fee_id"]), ("custom_fields", json.dumps({str(z["feld_id"]): u["fee_id"]})))]
    teile.append(f'--{grenze}\r\nContent-Disposition: form-data; name="document"; '
                 f'filename="{name}"\r\nContent-Type: application/octet-stream\r\n\r\n')
    return ("".join(teile).encode() + daten + f"\r\n--{grenze}--\r\n".encode(),
            f"multipart/form-data; boundary={grenze}")


def _senden(z: dict, u: dict) -> None:
    if u["mandate"] and not agent.mandate_path(u["mandate"]).is_dir():
        db.uebergabe_setzen(u, fehler="Der Fall ist archiviert")
        return
    try:
        daten = _schnappschuss(u)
    except _Sperrgrund as e:
        with analysen.fall_sperre:
            if _aktiver_ordner(u["mandate"]).is_dir():  # sonst gerade archiviert
                db.uebergabe_setzen(u, zustand="gesperrt", fehler=str(e))
        return
    if daten is None:
        db.uebergabe_setzen(u, fehler="Die Datei ändert sich gerade")
        return
    summe = hashlib.sha256(daten).hexdigest()
    # Auch vor dem ersten Senden: Nach dem Wiederherstellen einer älteren Sicherung kann
    # die Kopie schon da sein
    schon_da = any(_lage(z, u))
    with analysen.fall_sperre:  # nicht gleichzeitig archivieren
        if not _aktiver_ordner(u["mandate"]).is_dir() or \
                not db.uebergabe_senden(u["fee_id"], summe):
            return
    u = {**u, "zustand": "gesendet", "sha256": summe}
    if schon_da:
        return  # nur klären, nie noch einmal senden
    koerper, art = _formular(z, u, daten)
    try:
        task = _json(z, "POST", "/api/documents/post_document/", daten=koerper, art=art,
                     zeit=SENDEN_S)
    except PaperlessFehler as e:
        if not e.verbunden or e.status in (401, 403, 404, 405, 406, 429):
            db.uebergabe_setzen(u, zustand="wartet", gesendet=0, fehler=str(e))  # sicher nicht angenommen
        elif e.status in (400, 413, 415):
            db.uebergabe_setzen(u, zustand="abgelehnt", fehler=e.grund or str(e))
            return
        else:
            db.uebergabe_setzen(u, fehler=str(e))  # bleibt „gesendet“
        raise
    if isinstance(task, str) and re.fullmatch(r"[\w-]{1,72}", task, re.A):
        db.uebergabe_setzen(u, task_id=task)


def _klaeren(z: dict, u: dict) -> None:
    """Ergebnis einer vielleicht angekommenen Datei feststellen. Sendet nie."""
    aufgaben, docs, korb = _lage(z, u)

    def unklar(grund):
        db.uebergabe_setzen(u, zustand="unklar", fehler=grund)

    if len(docs) + len(korb) > 1:
        unklar("In Paperless gibt es mehrere Kopien")
    elif korb:
        unklar("Die Kopie liegt im Papierkorb von Paperless")
    elif docs:
        if grund := _kopie_pruefen(z, docs[0], u):
            unklar(grund)
        else:
            db.uebergabe_setzen(u, zustand="vorhanden", fehler="", paperless_id=docs[0]["id"])
    elif any(_laeuft(a) for a in aufgaben):
        if not 0 <= time.time() - u["gesendet"] <= VERARBEITUNG_S:
            unklar("Paperless ist seit mehr als einem Tag nicht fertig")
    elif any(a.get("status") == "success" for a in aufgaben):
        unklar("Paperless meldet Erfolg, aber die Kopie ist nicht zu finden")
    elif aufgaben:
        ergebnis = aufgaben[0].get("result_data")
        ergebnis = ergebnis if isinstance(ergebnis, dict) else {}
        # Paperless stellt den Dateinamen voran, hier nur die FEE-ID
        grund = re.sub(r".*fee-[0-9a-f]{32}\S*: ", "", _kurz(
            z, ergebnis.get("error_message") or ergebnis.get("reason"))) or (
            "doppelte Datei" if ergebnis.get("duplicate_of") else
            "ohne Angabe von Gründen" if aufgaben[0].get("status") in FERTIG else
            "Die Verarbeitung wurde abgebrochen, z. B. durch einen Neustart")
        db.uebergabe_setzen(u, zustand="abgelehnt", fehler=grund)
    elif not 0 <= time.time() - u["gesendet"] <= KARENZ_S:
        unklar("Paperless kennt weder eine Kopie noch eine Aufgabe dazu")


# ---------------------------------------------------------------- Löschen

def _loeschen(z: dict, a: dict) -> None:
    """Kopien einer FEE-ID entfernen. Erledigt erst, wenn alles leer und nichts unterwegs ist."""
    _, docs, korb = _lage(z, a)

    def eigenes(d):
        return d.get("owner") == z["nutzer_id"] and d.get("title") == a["fee_id"]

    entfernt = [d for d in docs if eigenes(d)]
    for d in entfernt:
        _anfrage(z, "DELETE", f"/api/documents/{d['id']}/")
    if entfernt:
        korb = _lage(z, a)[2]
    for d in filter(eigenes, korb):
        _anfrage(z, "POST", "/api/trash/",
                 daten=json.dumps({"documents": [d["id"]], "action": "empty"}).encode())
    aufgaben, docs, korb = _lage(z, a)
    grund = ""
    if docs or korb:
        grund = "Besitzer, Titel oder Feld der Kopie wurden geändert, oder sie ließ sich nicht löschen"
    elif any(_laeuft(x) for x in aufgaben):
        grund = "Paperless meldet noch eine offene Aufgabe"
    elif not aufgaben and a["gesendet"] and 0 <= time.time() - a["gesendet"] <= KARENZ_S:
        grund = "Es könnte noch eine Kopie auftauchen"
    else:
        ids = [a["paperless_id"], *(e.get("document_id") for x in aufgaben
                                    if isinstance(e := x.get("result_data"), dict))]
        for i in ids:
            if type(i) is int and i > 0 and _umbenannt(z, i):
                grund = "Titel und Feld der Kopie wurden in Paperless geändert. Bitte dort prüfen"
    db.loeschung_setzen(a["fee_id"], grund, geloescht=not grund)


def _umbenannt(z: dict, dok_id: int) -> bool:
    """Gibt es unter der bekannten Nummer ein Dokument ohne FEE-ID als Titel?

    Es wird nie angefasst: Nach einer Wiederherstellung kann es ein fremdes sein.
    """
    try:
        dok = _json(z, "GET", f"/api/documents/{dok_id}/?fields=id,title")
    except PaperlessFehler as e:
        if e.status == 404:
            return False
        raise
    titel = dok.get("title") if isinstance(dok, dict) else None
    return not (isinstance(titel, str) and RE_FEE_ID.fullmatch(titel))


# ---------------------------------------------------------------- Abgleich

def abgleich() -> dict:
    """Vergleicht alles, ändert aber nichts in Paperless."""
    z = verbindung_pruefen()
    docs = _alle(z, "/api/documents/",
                 {"fields": "id,title,owner,custom_fields", "ordering": "id"}, 500)
    korb = _papierkorb(z)
    zeilen, loeschungen = db.paperless_alles()  # nach dem Auflisten, sonst fehlten neue
    je_id: dict = {}
    for d in docs:
        for fee_id in {d.get("title"), _feldwert(z, d)}:
            je_id.setdefault(fee_id, []).append(d)
    auffaellig = 0
    for u in zeilen:
        treffer = je_id.get(u["fee_id"], [])
        if u["zugang"] != z["kennung"]:
            continue
        if u["zustand"] in ("abgelehnt", "gesperrt") and treffer:
            db.uebergabe_setzen(u, zustand="unklar", fehler="Eine Kopie ist aufgetaucht")
        elif u["zustand"] == "vorhanden":
            if len(treffer) != 1:
                hinweis = "In Paperless gibt es mehrere Kopien" if treffer \
                    else "Die Kopie fehlt in Paperless"
            else:
                try:
                    hinweis = _kopie_pruefen(z, treffer[0], u) or _original_pruefen(u)
                except PaperlessFehler as e:
                    if e.status is None:
                        raise
                    hinweis = f"Die Kopie lässt sich nicht prüfen. {e}"
                if treffer[0]["id"] != u["paperless_id"] and not hinweis:
                    db.uebergabe_setzen(u, paperless_id=treffer[0]["id"])
            if hinweis != u["hinweis"]:
                db.uebergabe_setzen(u, hinweis=hinweis)
            auffaellig += bool(hinweis)
    titel_korb = {d.get("title") for d in korb}
    for a in loeschungen:
        if a["geloescht"] and a["zugang"] == z["kennung"] and (
                a["fee_id"] in je_id or a["fee_id"] in titel_korb):
            db.loeschung_wieder_oeffnen(a["fee_id"])
    bekannt = {e["fee_id"] for e in (*zeilen, *loeschungen)}
    return {"geprueft": sum(u["zustand"] == "vorhanden" for u in zeilen),
            "auffaellig": auffaellig,
            "ohne_zuordnung": sum(d.get("owner") == z["nutzer_id"] and
                                  d.get("title") not in bekannt for d in docs)}


def _abgleich_faellig(cfg: dict) -> bool:
    if _abgleich_jetzt.is_set():
        return True
    if cfg["angehalten"] or not cfg["zugang"]:
        return False
    letzter = cfg["abgleich"]
    return not letzter or not 0 <= time.time() - letzter["zeit"] < (
        KARENZ_S if letzter["fehler"] else TAG)


def _abgleich_lauf() -> None:
    _abgleich_jetzt.clear()
    _stand["abgleich_laeuft"] = True
    ergebnis = {"zeit": int(time.time()), "fehler": ""}
    try:
        ergebnis |= abgleich()
    except Exception as e:  # noqa: BLE001 – der nächste Abgleich folgt erst in einer Stunde
        ergebnis["fehler"] = str(e) if isinstance(e, PaperlessFehler) \
            else f"Unerwarteter Fehler ({type(e).__name__})"
    finally:
        _stand["abgleich_laeuft"] = False
    db.paperless_aendern(lambda cfg: cfg.update(abgleich=ergebnis))


def abgleich_starten() -> None:
    _abgleich_jetzt.set()
    _wecker.set()


def sofort() -> None:
    db.paperless_sofort()
    _wecker.set()


# ---------------------------------------------------------------- Suche

def suche(q: str) -> dict:
    """Treffer als (FEE-ID, Text). Der Aufrufer ordnet sie aktiven Fällen zu."""
    cfg = db.paperless()
    if not cfg["aktiv"]:
        return {"treffer": [], "hinweis": ""}
    weg = {"treffer": [], "hinweis": "Paperless antwortet gerade nicht. Gezeigt werden nur die "
                                     "eigenen Treffer von FEE-Agent."}
    if not _suchen.acquire(blocking=False):
        return weg
    try:
        z = zugang()
        liste = _eintraege(_json(z, "GET", "/api/documents/?" + urlencode(
            {"text": q[:200], "page_size": 50, "fields": "id,title,owner"}), zeit=SUCHE_S))
    except PaperlessFehler as e:
        # 400: Paperless kann mit diesem Suchbegriff nichts anfangen
        return {"treffer": [], "hinweis": ""} if e.status == 400 else weg
    finally:
        _suchen.release()
    treffer = []
    for d in liste[:50]:
        u = db.uebergabe(d["title"]) if isinstance(d.get("title"), str) else None
        if u and d.get("owner") == z["nutzer_id"] and u["zugang"] == z["kennung"] \
                and u["zustand"] == "vorhanden" and u["paperless_id"] == d["id"]:
            hit = d.get("__search_hit__")
            text = hit.get("highlights") if isinstance(hit, dict) else ""
            text = re.sub(r"<[^<>]*>", "", text[:5000]) if isinstance(text, str) else ""
            treffer.append((u, _kurz(z, unescape(text))[:200]))
    return {"treffer": treffer, "hinweis": ""}


# ---------------------------------------------------------------- Anzeige

_TEXTE = {
    "wartet": "Original gespeichert. Wartet auf die Übergabe an Paperless",
    "gesendet": "Original gespeichert. An Paperless gesendet, Bestätigung steht aus",
    "vorhanden": "Geprüfte Kopie in Paperless",
    "abgelehnt": "Original gespeichert, Paperless hat es abgelehnt",
    "gesperrt": "Original gespeichert, nicht an Paperless gesendet",
    "unklar": "Original gespeichert. Unklar, ob es eine Kopie in Paperless gibt. "
              "Wird nicht erneut gesendet"}


def anzeige(u: dict | None) -> dict | None:
    if not u:
        return None
    grund = u["hinweis"] if u["zustand"] == "vorhanden" else u["fehler"]
    return {"zustand": u["zustand"], "auffaellig": bool(u["hinweis"]),
            "text": "Bitte prüfen: " + grund if u["zustand"] == "vorhanden" and grund
            else _TEXTE[u["zustand"]] + (f": {grund}" if grund else "")}


def status() -> dict:
    """Nur aus Datenbank, Speicher und Zugangsdatei. Fragt nie Paperless."""
    cfg = db.paperless()
    zeilen, loeschungen = db.paperless_alles()
    offen = [a for a in loeschungen if not a["geloescht"]]
    try:
        z, hindernis = zugang(), ""
        if cfg["zugang"] and cfg["zugang"] != z["kennung"]:
            hindernis = ANDERES
    except PaperlessFehler as e:
        hindernis = str(e)
    fehler = hindernis or _stand["fehler"]
    probleme = [u for u in zeilen if u["zustand"] in ("abgelehnt", "gesperrt", "unklar")
                or u["hinweis"]]
    warnungen = []
    if cfg["angehalten"]:
        warnungen.append("Paperless ist nach einer Wiederherstellung angehalten. Es wird weder "
                         "gesendet noch gelöscht, bis ein Admin in der Verwaltung fortsetzt.")
    if offen:
        warnungen.append(f"Noch nicht bestätigte Löschungen in Paperless: {len(offen)}."
                         + (f" {fehler}." if fehler else ""))
    elif cfg["aktiv"] and fehler:
        warnungen.append(f"Paperless: {fehler}. Dokumente werden später übergeben.")
    if unklar := sum(u["zustand"] == "unklar" or bool(u["hinweis"]) for u in zeilen):
        warnungen.append(f"Unklare oder abweichende Kopien in Paperless: {unklar}. "
                         "Details stehen in der Verwaltung.")
    zahlen = {k: sum(u["zustand"] == k for u in zeilen) for k in _TEXTE}
    return {"aktiv": cfg["aktiv"], "angehalten": cfg["angehalten"], "hindernis": hindernis,
            "fehler": fehler, "warnungen": warnungen, "zahlen": zahlen,
            "probleme": [{"mandate": u["mandate"], "datei": u["datei"], **anzeige(u)}
                         for u in probleme[:100]], "probleme_gesamt": len(probleme),
            "loeschungen": [{k: a[k] for k in ("fee_id", "erstellt", "fehler")}
                            for a in offen[:20]], "loeschungen_offen": len(offen),
            "abgleich": cfg["abgleich"],
            "abgleich_laeuft": _stand["abgleich_laeuft"] or _abgleich_jetzt.is_set()}


# ---------------------------------------------------------------- Hintergrund

def _einzeln(tabelle: str, e: dict, schritt) -> None:
    """Ein Problemfall hält die anderen nicht auf, ein allgemeiner Ausfall beendet den Takt."""
    db.geprueft(tabelle, e["fee_id"])
    try:
        schritt(e)
    except PaperlessFehler as f:
        if f.status is None or f.status in (401, 403, 406, 429):
            raise
        _stand["fehler"] = str(f)


def takt() -> bool:
    """Ein Durchlauf, zuerst die Löschaufträge. False = Paperless ist gestört."""
    cfg = db.paperless()
    try:
        if not cfg["angehalten"] and cfg["zugang"]:
            auftraege = db.loeschungen_faellig(cfg["zugang"])
            zeilen = db.uebergaben_faellig(cfg["zugang"], cfg["aktiv"])
            if auftraege or zeilen:
                z = verbindung_pruefen()
                _stand["fehler"] = ""
                for a in auftraege:
                    _einzeln("paperless_loeschungen", a, lambda e: _loeschen(z, e))
                for u in zeilen:
                    _einzeln("uebergaben", u, lambda e: (
                        _senden if e["zustand"] == "wartet" else _klaeren)(z, e))
    except PaperlessFehler as e:
        _stand["fehler"] = str(e)
    if _abgleich_faellig(cfg):
        _abgleich_lauf()
    return not _stand["fehler"]


def _schleife() -> None:
    while True:
        try:
            gut = takt()
        except Exception as e:  # noqa: BLE001 – nächster Versuch beim nächsten Takt
            gut = False
            _stand["fehler"] = f"Unerwarteter Fehler ({type(e).__name__})"
            _protokoll(_stand["fehler"])
        _wecker.wait(5 if gut else 60)
        _wecker.clear()


def starten() -> None:
    """Nur aus server.main(), nie beim Import."""
    threading.Thread(target=_schleife, name="paperless", daemon=True).start()
