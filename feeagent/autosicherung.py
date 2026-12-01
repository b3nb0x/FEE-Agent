"""Automatische Sicherungen: Zeitplan, Ablauf, Aufbewahrung und Status.

shortcut: ein Serverprozess. Bei mehreren Prozessen wäre eine Sperre in der
Datenbank nötig, sonst liefen Sicherungen doppelt.
"""
import hashlib
import re
import secrets
import sys
import threading
import time

from . import agent, db, schluessel, sicherung
from .sicherung import Belegt, SicherungsFehler, meldung
from .sicherungsziel import pfad, ziel_oeffnen

STUNDE, TAG = 3600, 86400
TAKT_S = 15 * 60
AUFBEWAHREN_TAGE = 30
MINDESTENS = 3
LUECKE_S = 72 * STUNDE
WARNEN_S = 48 * STUNDE
ABLAUF_WARNUNG_S = 30 * TAG
_RE_DATEI = re.compile(r"fee-auto-.*\.zip\.gpg")

# Ein automatischer Lauf oder das Einrichten des Ziels. Kann bei hängendem NAS lange
# belegt sein, deshalb warten Web-Anfragen nie darauf.
# Reihenfolge: lauf_sperre → sicherung.sperre → Datenbank-Transaktion.
lauf_sperre = threading.Lock()

_ziel_auftrag = {"laeuft": False, "fehler": ""}


def _protokoll(text: str) -> None:
    print(f"FEE-Agent, automatische Sicherung: {text}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------- Ablauf

def _letzte(alle: list, *status: str) -> dict | None:
    return next((r for r in alle if r["status"] in status), None)  # neueste zuerst


def _aktuelle(cfg: dict) -> list:
    """Nur Läufe mit diesem Ziel und Schlüssel: Ältere schützen nach einem Wechsel nicht."""
    return [r for r in db.sicherungen() if r["ziel_id"] == cfg["ziel_id"]
            and r["schluessel"] == cfg["fingerabdruck"]]


def faellig() -> bool:
    cfg = db.autosicherung()
    if not cfg["aktiv"]:
        return False
    alle, jetzt = _aktuelle(cfg), time.time()
    letzter, erfolg = _letzte(alle, "ok", "fehler"), _letzte(alle, "ok")
    # Liegt ein Zeitpunkt in der Zukunft, wurde die Uhr verstellt: lieber sichern
    if letzter and letzter["status"] == "fehler" and \
            0 <= jetzt - letzter["beendet"] < STUNDE:
        return False
    return not erfolg or not 0 <= jetzt - erfolg["beendet"] <= TAG


def pruefen() -> bool:
    """Ein Takt des Zeitplans. True = es lief eine Sicherung."""
    if not faellig() or not lauf_sperre.acquire(blocking=False):
        return False
    try:
        _lauf("zeitplan")
    finally:
        lauf_sperre.release()
    return True


def jetzt_starten() -> None:
    """Sofort im Hintergrund sichern, ohne auf das Ziel zu warten."""
    if not db.autosicherung()["aktiv"]:
        raise SicherungsFehler("Automatische Sicherungen sind ausgeschaltet")
    _im_hintergrund(lambda: _lauf("sofort"))


def _im_hintergrund(aufgabe) -> None:
    if not lauf_sperre.acquire(blocking=False):
        raise Belegt("Gerade läuft eine automatische Sicherung, oder das Ziel wird eingerichtet")

    def lauf():
        try:
            aufgabe()
        finally:
            lauf_sperre.release()
    try:
        threading.Thread(target=lauf, name="autosicherung", daemon=True).start()
    except BaseException:
        lauf_sperre.release()
        raise


def _lauf(art: str) -> None:
    """Ein vollständiger Lauf. Der Aufrufer hält lauf_sperre."""
    rid, vorher = None, None
    try:
        db.sicherungen_unterbrochen()
        cfg, vorher = db.autosicherung(), _letzte(db.sicherungen(), "ok", "fehler")
        rid = db.sicherung_neu(art, cfg["ziel_id"], cfg["fingerabdruck"])
        with ziel_oeffnen(agent.MANDATE_DIR) as ziel:
            ziel.marke_pruefen(cfg["ziel_id"])
            warnung = _abgleichen(ziel, cfg["ziel_id"])
            _sichern(rid, ziel, cfg)
            db.sicherung_setzen(rid, status="ok", beendet=int(time.time()))
            _nacharbeiten(rid, ziel, cfg["ziel_id"], warnung)
    except Exception as e:  # noqa: BLE001 – der Zeitplan muss weiterlaufen
        _fehlgeschlagen(rid, vorher, meldung(e))


def _sichern(rid: int, ziel, cfg: dict) -> None:
    with sicherung.arbeitsordner() as td:
        geheim = td / "fertig.gpg"
        with sicherung.sperre:
            sicherung.aufraeumen()
            fertig = sicherung.bauen(td, agent.MANDATE_DIR, sicherung.sicherungsordner(),
                                     faktor=2, streng=True)
            schluessel.verschluesseln(cfg["schluessel"], cfg["fingerabdruck"], fertig, geheim)
            fertig.unlink()
        with open(geheim, "rb") as f:
            summe = hashlib.file_digest(f, "sha256").hexdigest()
        # Wurde inzwischen abgeschaltet oder neu eingerichtet, kommt nichts mehr aufs Ziel
        neu = db.autosicherung()
        if any(neu[k] != cfg[k] for k in ("aktiv", "schluessel", "fingerabdruck", "ziel_id")):
            raise SicherungsFehler("Die Einrichtung wurde während der Sicherung geändert")
        name = f"fee-auto-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(8)}.zip.gpg"
        # Erst eintragen, dann kopieren: So bleibt auch eine unterbrochene Kopie bekannt
        db.sicherung_setzen(rid, datei=name, sha256=summe, bytes=geheim.stat().st_size)
        ziel.marke_pruefen(cfg["ziel_id"])
        ziel.ablegen(geheim, name, summe)


def _abgleichen(ziel, ziel_id: str) -> str:
    """Unterbrochene Läufe klären: Reste entfernen, vollständige Dateien übernehmen.

    Eine unlesbare alte Datei darf neue Sicherungen nicht verhindern. Liefert eine
    Warnung oder "".
    """
    warnung = ""
    for r in db.sicherungen():
        if r["status"] != "fehler" or not r["datei"] or r["geloescht_am"] \
                or r["ziel_id"] != ziel_id:
            continue
        try:
            ziel.rest_entfernen(r["datei"])
            ist = ziel.summe(r["datei"])
        except (OSError, SicherungsFehler) as e:
            warnung = f"Unterbrochene Sicherung #{r['id']} ist nicht prüfbar. {meldung(e)}"
            continue
        if ist is None:
            db.sicherung_setzen(r["id"], geloescht_am=int(time.time()))
        elif ist[0] == r["sha256"]:  # nur der letzte Datenbankeintrag fehlte
            # Ihr Inhalt ist so alt wie ihr Start, nicht wie der Neustart danach
            db.sicherung_setzen(r["id"], status="ok", beendet=r["gestartet"],
                                fehler="Nachträglich bestätigt")
    return warnung


def _fehlende_faelle() -> int:
    """Fälle in der Datenbank ohne Ordner, z. B. weil ein Datenträger nicht eingehängt ist."""
    archiv = agent.MANDATE_DIR / "_archiv"
    archiviert = {m[1] for p in (archiv.iterdir() if archiv.is_dir() else ())
                  if (m := re.fullmatch(r"(.+)-\d{10,}", p.name))}
    return sum(s not in archiviert and not agent.mandate_path(s).is_dir() for s in db.alle_meta())


def _nacharbeiten(rid: int, ziel, ziel_id: str, warnung: str) -> None:
    """Fehler hier machen aus einer guten Sicherung keine fehlgeschlagene."""
    try:
        db.audit("System", "autosicherung-erfolg", "", f"#{rid}")
        if fehlen := _fehlende_faelle():
            # Sonst würden unvollständige Sicherungen nach und nach die vollständigen ersetzen
            neue = (f"Zu Fällen in der Datenbank fehlt der Ordner (Anzahl: {fehlen}). Diese "
                    "Sicherung ist deshalb vielleicht unvollständig. Alte werden nicht gelöscht.")
        else:
            neue = _aufbewahren(ziel, ziel_id)
        warnung = " ".join(filter(None, (warnung, neue)))
        bekannt = {r["datei"] for r in db.sicherungen() if not r["geloescht_am"]}
        unbekannt = sum(bool(_RE_DATEI.fullmatch(n)) for n in ziel.namen() - bekannt)
    except Exception as e:  # noqa: BLE001
        warnung, unbekannt = f"{warnung} Aufräumen fehlgeschlagen. {meldung(e)}".strip(), None
    if warnung:
        _protokoll(warnung)
    try:
        def merken(cfg):
            cfg["warnung"] = warnung
            if unbekannt is not None:
                cfg["unbekannt"] = unbekannt
        db.autosicherung_aendern(merken)
    except Exception as e:  # noqa: BLE001
        _protokoll(meldung(e))


def _fehlgeschlagen(rid: int | None, vorher: dict | None, text: str) -> None:
    _protokoll(text)
    try:
        if rid is None:
            return
        db.sicherung_setzen(rid, status="fehler", beendet=int(time.time()), fehler=text)
        if not vorher or vorher["status"] != "fehler":  # nur der erste Fehler einer Reihe
            db.audit("System", "autosicherung-fehler", "", f"#{rid}: {text}")
    except Exception as e:  # noqa: BLE001 – z. B. Datenbank nicht erreichbar
        _protokoll(meldung(e))


# ---------------------------------------------------------------- Aufbewahrung

def _alter(gute: list) -> dict:
    """Alter in Sekunden je ID, unabhängig von der aktuellen Uhrzeit.

    Gezählt werden die Abstände zwischen aufeinanderfolgenden guten Sicherungen.
    Rückwärts oder mehr als 72 Stunden zählt nicht: Nach einem Uhrensprung wird
    dadurch höchstens zu spät gelöscht. Wochenenden zählen noch mit.
    """
    alter, summe = {r["id"]: 0 for r in gute[:1]}, 0
    for neuer, aelter in zip(gute, gute[1:]):
        abstand = neuer["gestartet"] - aelter["gestartet"]
        summe += abstand if 0 <= abstand <= LUECKE_S else 0
        alter[aelter["id"]] = summe
    return alter


def _aufbewahren(ziel, ziel_id: str) -> str:
    """Alte automatische Sicherungen löschen; liefert eine Warnung oder ""."""
    gute = [r for r in db.sicherungen() if r["status"] == "ok"]
    alter = _alter(gute)
    hier = [r for r in gute if r["ziel_id"] == ziel_id and not r["geloescht_am"]]
    alte = [r for r in hier[MINDESTENS:] if alter[r["id"]] > AUFBEWAHREN_TAGE * TAG]
    if not alte:
        return ""
    for r in hier[:MINDESTENS]:
        ist = ziel.summe(r["datei"])
        if ist is None or ist[0] != r["sha256"]:
            return (f"Sicherung #{r['id']} (eine der {MINDESTENS} neuesten) fehlt auf dem Ziel "
                    "oder ist beschädigt. Es wurde nichts gelöscht.")
    warnung = ""
    for r in alte:
        try:
            geloescht = ziel.loeschen(r["datei"], r["sha256"])
        except (OSError, SicherungsFehler) as e:
            warnung = f"Sicherung #{r['id']} wurde nicht gelöscht. {meldung(e)}"
            continue
        db.sicherung_setzen(r["id"], geloescht_am=int(time.time()),
                            **({} if geloescht else {"fehler": "Fehlte schon auf dem Ziel"}))
        if not geloescht:
            warnung = f"Sicherung #{r['id']} fehlte schon auf dem Ziel."
    return warnung


# ---------------------------------------------------------------- Einrichten

def hindernis(cfg: dict) -> str:
    """Grund, warum sich die Automatik nicht einschalten lässt ("" = keiner)."""
    if pfad() is None:
        return "FEE_BACKUP_EXTERN ist nicht gesetzt"
    if not schluessel.vorhanden():
        return "GnuPG (gpg) ist nicht installiert"
    if not cfg["schluessel"]:
        return "Es ist noch kein öffentlicher Schlüssel gespeichert"
    if not cfg["bestaetigt_am"]:
        return "Der Schlüssel wurde noch nicht mit dem Kontrollcode geprüft"
    if cfg["ablauf"] and cfg["ablauf"] <= time.time():
        return "Der Schlüssel ist abgelaufen"
    if not cfg["ziel_id"]:
        return "Das Sicherungsziel ist noch nicht eingerichtet"
    return ""


def ziel_einrichten(nutzer: str) -> None:
    """Im Hintergrund: Ein hängendes NAS darf keine Web-Anfrage blockieren."""
    if pfad() is None:
        raise SicherungsFehler("FEE_BACKUP_EXTERN ist nicht gesetzt")

    def aufgabe():
        try:
            _ziel_einrichten(nutzer)
            _ziel_auftrag.update(laeuft=False, fehler="")
        except Exception as e:  # noqa: BLE001
            _protokoll(meldung(e))
            _ziel_auftrag.update(laeuft=False, fehler=meldung(e))

    def start():
        _ziel_auftrag.update(laeuft=True, fehler="")
        aufgabe()
    _im_hintergrund(start)


def _ziel_einrichten(nutzer: str) -> None:
    alt = db.autosicherung()["ziel_id"]
    with ziel_oeffnen(agent.MANDATE_DIR) as ziel:
        if alt:
            try:
                ziel.marke_pruefen(alt)
                return  # schon eingerichtet
            except SicherungsFehler:
                pass  # ein anderes Ziel: nur mit neuer Kennung
        neu = ziel.marke_anlegen()
        try:
            db.autosicherung_aendern(lambda cfg: cfg.update(
                ziel_id=neu, ziel_am=int(time.time()), aktiv=False, warnung="", unbekannt=0))
        except BaseException:
            ziel.marke_entfernen()
            raise
    db.audit(nutzer, "autosicherung-ziel")


# ---------------------------------------------------------------- Status

def status() -> dict:
    """Nur aus Datenbank und Speicher. Berührt nie das Sicherungsziel."""
    cfg, alle, jetzt = db.autosicherung(), db.sicherungen(), time.time()
    aktuelle = _aktuelle(cfg)
    erfolg, letzter = _letzte(aktuelle, "ok"), _letzte(aktuelle, "ok", "fehler")
    warnungen = []
    if cfg["aktiv"]:
        if cfg["warnung"]:
            warnungen.append(f"Automatische Sicherung: {cfg['warnung']}")
        if letzter and letzter["status"] == "fehler":
            warnungen.append("Die letzte automatische Sicherung ist fehlgeschlagen: "
                             + letzter["fehler"])
        vergangen = jetzt - (erfolg["beendet"] if erfolg else cfg["aktiv_seit"])
        if vergangen > WARNEN_S:
            warnungen.append("Seit mehr als 48 Stunden ist keine automatische Sicherung gelungen.")
        elif vergangen < -STUNDE:
            warnungen.append("Die letzte automatische Sicherung liegt in der Zukunft. "
                             "Bitte die Uhr dieses Rechners prüfen.")
        if cfg["ablauf"] and cfg["ablauf"] - jetzt < ABLAUF_WARNUNG_S:
            warnungen.append("Der Schlüssel für automatische Sicherungen läuft bald ab oder ist "
                             "abgelaufen. Bitte rechtzeitig verlängern oder ersetzen.")
    loeschung = db.letzte_loeschung()
    offen = sum(not r["geloescht_am"] and bool(r["datei"] or r["status"] == "laeuft")
                for r in alle if loeschung and r["id"] <= loeschung["bis_id"])
    code = cfg["code"]
    return {
        "aktiv": cfg["aktiv"], "hindernis": hindernis(cfg), "warnungen": warnungen,
        "ziel_pfad": str(pfad() or ""), "ziel_am": cfg["ziel_am"],
        "ziel_laeuft": _ziel_auftrag["laeuft"], "ziel_fehler": _ziel_auftrag["fehler"],
        "fingerabdruck": cfg["fingerabdruck"], "ablauf": cfg["ablauf"],
        "bestaetigt_am": cfg["bestaetigt_am"], "code_offen": schluessel.code_gueltig(code),
        "letzter_erfolg": erfolg["beendet"] if erfolg else 0,
        "aufraeumen": cfg["warnung"], "unbekannt": cfg["unbekannt"],
        "loeschung_offen": offen, "loeschung_am": loeschung["zeit"] if loeschung else 0,
        "tage": AUFBEWAHREN_TAGE, "mindestens": MINDESTENS,
        "laeufe": [{k: r[k] for k in ("id", "gestartet", "beendet", "art", "datei", "bytes",
                                      "status", "fehler", "geloescht_am")} for r in alle[:10]]}


# ---------------------------------------------------------------- Zeitplan

def _schleife() -> None:
    try:
        db.sicherungen_unterbrochen()
        with sicherung.sperre:
            sicherung.aufraeumen()
    except Exception as e:  # noqa: BLE001
        _protokoll(meldung(e))
    while True:
        try:
            pruefen()
        except Exception as e:  # noqa: BLE001 – nächster Versuch beim nächsten Takt
            _protokoll(meldung(e))
        time.sleep(TAKT_S)


def starten() -> None:
    """Nur aus server.main(), nie beim Import: Tests starten so keinen Zeitplan."""
    threading.Thread(target=_schleife, name="sicherungsplan", daemon=True).start()
