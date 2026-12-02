"""Paperless-Anbindung gegen einen nachgebildeten Server auf 127.0.0.1. Nur erfundene Daten."""
import email
import email.policy
import hashlib
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import tarfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

REPO = Path(__file__).resolve().parent.parent
TOKEN, KENNUNG, NUTZER, FELD = "ab" * 20, "c0" * 8, 7, 3
STUNDE = 3600


class Paperless:
    """Antwortet wie Paperless 3.5.1, soweit FEE-Agent es nutzt (dort nachgemessen)."""

    def __init__(self):
        self.docs, self.korb, self.tasks, self.hochgeladen, self.anfragen = {}, {}, [], [], []
        self.naechste = 100
        self.ergebnis = "success"  # oder failure, pending, started
        self.stoerung = None       # stoerung(methode, pfad) -> (Status, Körper, Kopf) oder None
        self.nach_annahme = None   # wird nach dem Speichern eines Uploads aufgerufen
        pl = self

        class Anfrage(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def bearbeiten(self):
                daten = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                u = urlsplit(self.path)
                pl.anfragen.append((self.command, u.path, dict(self.headers)))
                r = pl.stoerung and pl.stoerung(self.command, u.path)
                if r is None:
                    r = pl.antwort(self.command, u.path, {
                        k: v[0] for k, v in parse_qs(u.query).items()}, daten, self.headers)
                if r == "abbruch":
                    self.close_connection = True
                    return
                status, koerper, kopf = (*r, {})[:3]
                if not isinstance(koerper, bytes):
                    koerper = json.dumps(koerper).encode()
                self.send_response(status)
                for k, v in {"Content-Length": str(len(koerper)), **kopf}.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(koerper)

            do_GET = do_POST = do_DELETE = bearbeiten

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Anfrage)
        self.server.daemon_threads = True
        self.server.handle_error = lambda *_: None  # der Client bricht absichtlich ab
        assert self.server.server_port >= 18000
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    @property
    def uploads(self):
        return len(self.hochgeladen)

    def doc(self, title, owner=NUTZER, feld=None, summe="", **rest):
        self.naechste += 1
        self.docs[self.naechste] = {
            "id": self.naechste, "title": title, "owner": owner, "summe": summe, "text": "",
            "custom_fields": [{"field": FELD, "value": title if feld is None else feld}], **rest}
        return self.naechste

    def fertigstellen(self, t, status):
        t["status"] = status
        if status == "success":
            t["result_data"] = {"document_id": self.doc(t["titel"], summe=t["summe"],
                                                        text=t["text"])}
        elif status == "failure":
            t["result_data"] = {"error_message": f"{t['input_data']['filename']}: Profil <b>BASIC</b>"
                                                 f" nicht erlaubt {TOKEN}"}

    def _liste(self, alle, q):
        n, seite = int(q.get("page_size", 25)), int(q.get("page", 1))
        return 200, {"count": len(alle), "results": alle[(seite - 1) * n:seite * n]}

    def antwort(self, methode, pfad, q, daten, kopf):
        if kopf["Authorization"] != f"Token {TOKEN}":
            return 401, {}
        if kopf["Accept"] != "application/json; version=10":
            return 406, {}
        if pfad == f"/api/custom_fields/{FELD}/":
            return 200, {"id": FELD, "name": "FEE-ID", "data_type": "string"}
        if pfad == "/api/documents/post_document/":
            m = email.message_from_bytes(
                b"Content-Type: " + kopf["Content-Type"].encode() + b"\r\n\r\n" + daten,
                policy=email.policy.HTTP)
            teile = {p.get_param("name", header="content-disposition"): p for p in m.iter_parts()}
            datei = teile["document"].get_payload(decode=True)
            titel = teile["title"].get_content().strip()
            self.hochgeladen.append({"titel": titel, "datei": datei,
                                     "name": teile["document"].get_filename(), "roh": daten})
            assert json.loads(teile["custom_fields"].get_content()) == {str(FELD): titel}
            t = {"id": len(self.tasks) + 1, "task_id": f"task-{len(self.tasks)}", "titel": titel,
                 "status": "pending", "input_data": {"filename": teile["document"].get_filename()},
                 "summe": hashlib.sha256(datei).hexdigest(), "result_data": None,
                 "text": datei.decode("utf-8", "replace")}
            self.tasks.append(t)
            self.fertigstellen(t, self.ergebnis)
            if self.nach_annahme and (r := self.nach_annahme()):
                return r
            return 200, t["task_id"]
        if pfad == "/api/tasks/":
            return self._liste([t for t in self.tasks if t["task_id"] == q.get("task_id") or (
                "name" in q and q["name"] in t["input_data"]["filename"])], q)
        if pfad == "/api/trash/":
            if methode == "POST":
                for i in json.loads(daten)["documents"]:
                    del self.korb[i]
                return 200, {"result": "OK"}
            return self._liste([{**d, "custom_fields": []} for d in self.korb.values()], q)
        if pfad == "/api/documents/":
            docs = list(self.docs.values())
            if "title__iexact" in q:
                docs = [d for d in docs if d["title"].lower() == q["title__iexact"].lower()]
            if "custom_field_query" in q:
                feld, _, wert = json.loads(q["custom_field_query"])
                docs = [d for d in docs if {"field": feld, "value": wert} in d["custom_fields"]]
            if "text" in q:
                docs = [{**d, "__search_hit__": {"highlights": d.get("hit", d["text"])}}
                        for d in docs if q["text"].lower() in d["text"].lower()]
            return self._liste(docs, q)
        if m := re.fullmatch(r"/api/documents/(\d+)/(metadata/)?", pfad):
            d = self.docs.get(int(m[1]))
            if not d:
                return 404, {}
            if methode == "DELETE":
                self.korb[d["id"]] = self.docs.pop(d["id"])
                return 204, b""
            return 200, {"original_checksum": d["summe"]} if m[2] else d
        return 404, {}


@pytest.fixture()
def pl(client, tmp_path, monkeypatch):
    """Eingerichtetes und eingeschaltetes Paperless."""
    import feeagent.paperless as paperless
    server = Paperless()
    datei = tmp_path / "paperless.json"
    datei.write_text(json.dumps({"kennung": KENNUNG, "nutzer_id": NUTZER, "feld_id": FELD,
                                 "token": TOKEN}))
    monkeypatch.setenv("FEE_PAPERLESS_URL", f"http://127.0.0.1:{server.server.server_port}")
    monkeypatch.setenv("FEE_PAPERLESS_ZUGANG", str(datei))
    monkeypatch.setattr(paperless, "_stand", {"fehler": "", "abgleich_laeuft": False})
    paperless._abgleich_jetzt.clear()
    assert client.put("/api/paperless/aktiv", json={"aktiv": True}).status_code == 200
    server.client, server.zugang = client, datei
    yield server
    server.server.shutdown()
    server.server.server_close()


def fall(client, slug="akte"):
    assert client.post("/api/mandates", json={"slug": slug, "anzeigename": "X"}).status_code == 200


def upload(client, inhalt=b"Erfundener Text", name="brief.txt", slug="akte"):
    return client.post(f"/api/mandates/{slug}/documents", files={"file": (name, inhalt)})


def u(slug="akte", datei="brief.txt"):
    import feeagent.db as db
    return db.uebergaben(slug).get(datei)


def takt(mal=1):
    """Wie nach der Wartezeit: alles Offene ist fällig."""
    import feeagent.db as db
    import feeagent.paperless as paperless
    for _ in range(mal):
        db.paperless_sofort()
        paperless.takt()


def altern(sekunden):
    import feeagent.db as db
    with db.conn() as c:
        c.execute("UPDATE uebergaben SET gesendet=gesendet-? WHERE gesendet>0", (sekunden,))
        c.execute("UPDATE paperless_loeschungen SET gesendet=gesendet-? WHERE gesendet>0",
                  (sekunden,))


def archivieren(client, slug="akte"):
    assert client.delete(f"/api/mandates/{slug}?trotzdem=true").status_code == 200
    return next(a["name"] for a in client.get("/api/archiv").json() if a["slug"] == slug)


def loeschen(client, slug="akte"):
    r = client.request("DELETE", f"/api/archiv/{archivieren(client, slug)}",
                       json={"bestaetigung": slug, "grund": "test"})
    assert r.status_code == 200, r.text


def auftraege():
    import feeagent.db as db
    return db.paperless_alles()[1]


# ---------------------------------------------------------------- Übergabe

def test_neutrale_uebergabe_mit_pruefung(client, pl):
    fall(client, "mueller-gegen-meier")
    assert upload(client, name="Kündigung Müller.TXT",
                  slug="mueller-gegen-meier").status_code == 200
    assert u("mueller-gegen-meier", "Kündigung Müller.TXT")["zustand"] == "wartet"
    takt()
    assert u("mueller-gegen-meier", "Kündigung Müller.TXT")["zustand"] == "gesendet"
    takt()
    z = u("mueller-gegen-meier", "Kündigung Müller.TXT")
    assert z["zustand"] == "vorhanden" and z["paperless_id"] in pl.docs and z["task_id"] == "task-0"
    assert re.fullmatch(r"fee-[0-9a-f]{32}", z["fee_id"])
    assert z["sha256"] == hashlib.sha256(b"Erfundener Text").hexdigest()
    hoch = pl.hochgeladen[0]
    assert hoch["titel"] == z["fee_id"] and hoch["name"] == z["fee_id"] + ".txt"
    assert hoch["datei"] == b"Erfundener Text"
    assert not re.search(rb"(?i)m(\xc3\xbc|ue|u)ller|meier|ndigung", hoch["roh"])
    d = client.get("/api/mandates/mueller-gegen-meier/dokumente").json()[0]
    assert d["paperless"] == {"zustand": "vorhanden", "auffaellig": False,
                              "text": "Geprüfte Kopie in Paperless"}
    assert "paperless-vorhanden" in [a["aktion"] for a in
                                     client.get("/api/audit?mandate=mueller-gegen-meier").json()]


def test_schalter_aus_sendet_nichts(client, pl):
    fall(client)
    upload(client)
    assert client.put("/api/paperless/aktiv", json={"aktiv": False}).status_code == 200
    takt(2)
    assert pl.uploads == 0 and u()["zustand"] == "wartet"
    upload(client, name="spaeter.txt")
    assert u(datei="spaeter.txt") is None
    weg = "/api/mandates/akte/paperless?name=spaeter.txt"
    assert client.post(weg).status_code == 409
    client.put("/api/paperless/aktiv", json={"aktiv": True})
    takt(2)
    assert u()["zustand"] == "vorhanden" and u(datei="spaeter.txt") is None  # nur von Hand
    assert client.post(weg).status_code == 200 and client.post(weg).status_code == 409
    takt(2)
    assert u(datei="spaeter.txt")["zustand"] == "vorhanden" and pl.uploads == 2
    assert client.post("/api/mandates/akte/paperless?name=../MANDAT.md").status_code == 404


def test_ausschalten_waehrend_der_suche_verhindert_das_senden(client, pl):
    fall(client)
    upload(client)

    def stoerung(methode, pfad):
        if pfad == "/api/trash/":
            client.put("/api/paperless/aktiv", json={"aktiv": False})
    pl.stoerung = stoerung
    takt()
    assert pl.uploads == 0 and u()["zustand"] == "wartet"


def test_standard_aus_und_ohne_zugang_nicht_einschaltbar(client, monkeypatch):
    monkeypatch.delenv("FEE_PAPERLESS_URL", raising=False)
    s = client.get("/api/paperless/status").json()
    assert s["aktiv"] is False and "nicht eingerichtet" in s["hindernis"] and not s["warnungen"]
    assert client.put("/api/paperless/aktiv", json={"aktiv": True}).status_code == 409
    fall(client)
    assert upload(client).status_code == 200 and u() is None
    r = client.get("/api/suche/paperless?q=Erfundener").json()
    assert r == {"treffer": [], "hinweis": ""}


def test_alle_wege_werden_vorgemerkt(client, pl, tmp_path):
    """Upload, E-Mail-Anhang (auch verschachtelt und unlesbar) und beA-Import."""
    import feeagent.agent as agent
    import feeagent.bea as bea
    from email.message import EmailMessage
    innen = EmailMessage()
    innen["Subject"] = "innen"
    innen.set_content("Text")
    innen.add_attachment(b"tief", maintype="application", subtype="octet-stream", filename="tief.txt")
    aussen = EmailMessage()
    aussen["Subject"] = "aussen"
    aussen.set_content("Text")
    aussen.add_attachment(b"x", maintype="application", subtype="octet-stream", filename="a.unbekannt")
    aussen.add_attachment(innen, filename="innen.eml")
    fall(client)
    r = upload(client, aussen.as_bytes(), "mail.eml").json()
    assert len(r["anhaenge_fehler"]) == 1
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "bea.xml").write_text("<nachricht><frist>2030-12-20</frist></nachricht>")
    (inbox / "kaputt.xml").write_text("<nachricht>")
    r = bea.posteingang_importieren(agent.mandate_path("akte"), inbox)
    assert r["neu"] == 2 and [f["datei"] for f in r["fehlgeschlagen"]] == ["kaputt.xml"]
    import feeagent.db as db
    eingang = {p.name for p in (agent.mandate_path("akte") / "eingang").iterdir()}
    assert {"mail.eml", "a.unbekannt", "innen.eml", "tief.txt", "bea.xml", "kaputt.xml"} == eingang
    assert set(db.uebergaben("akte")) == eingang


def test_gleiche_datei_je_fall_eine_kopie(client, pl):
    for slug in ("eins", "zwei"):
        fall(client, slug)
        upload(client, slug=slug)
        upload(client, slug=slug)  # dieselbe Datei noch einmal
    takt(3)
    assert pl.uploads == len(pl.docs) == 2
    assert u("eins")["fee_id"] != u("zwei")["fee_id"]
    assert u("eins")["paperless_id"] != u("zwei")["paperless_id"]


def test_datenbankfehler_verhindert_keine_aufnahme(client, pl, monkeypatch, capsys):
    import feeagent.db as db

    def kaputt(*_):
        raise sqlite3.OperationalError("geheim/akte")
    fall(client)
    monkeypatch.setattr(db, "uebergabe_neu", kaputt)
    assert upload(client).status_code == 200
    assert "vormerken" in (aus := capsys.readouterr().err) and "geheim" not in aus


# ---------------------------------------------------------------- Nie doppelt

@pytest.mark.parametrize("antwort", [
    "abbruch", (500, b"kaputt"), (502, b""), (302, b"", {"Location": "/api/anders/"}),
    (200, b"kein json"), (200, {"x": 1}), (200, b"[" * 100_000)])
def test_antwort_nach_annahme_verloren(client, pl, antwort):
    """Die Aufgabe findet sich über den Dateinamen wieder, es gibt keine zweite Kopie."""
    fall(client)
    upload(client)
    pl.nach_annahme = lambda: antwort
    takt()
    assert (u()["zustand"], u()["task_id"], pl.uploads) == ("gesendet", "", 1)
    takt(3)
    assert (u()["zustand"], pl.uploads, len(pl.docs)) == ("vorhanden", 1, 1)
    assert "/api/anders/" not in [a[1] for a in pl.anfragen]


def test_zeitueberschreitung_vor_und_nach_der_annahme(client, pl, monkeypatch):
    import feeagent.paperless as paperless
    monkeypatch.setattr(paperless, "SENDEN_S", 0.3)
    weiter = threading.Event()
    fall(client)
    upload(client, name="danach.txt")
    pl.nach_annahme = lambda: weiter.wait(10) and None
    takt()
    assert u(datei="danach.txt")["zustand"] == "gesendet"
    weiter.set()
    pl.nach_annahme = None
    takt()
    assert (u(datei="danach.txt")["zustand"], pl.uploads) == ("vorhanden", 1)

    # Noch nicht angenommen: Die leere Suche direkt danach beweist nichts
    angenommen, gesendet = threading.Event(), threading.Event()

    def stoerung(methode, pfad):
        if pfad.endswith("post_document/"):
            gesendet.set()
            angenommen.wait(10)
    pl.stoerung = stoerung
    upload(client, name="davor.txt")
    takt()
    assert gesendet.is_set() and u(datei="davor.txt")["zustand"] == "gesendet"
    takt(3)
    assert (u(datei="davor.txt")["zustand"], pl.uploads) == ("gesendet", 1)
    altern(STUNDE + 60)
    takt(3)
    assert (u(datei="davor.txt")["zustand"], pl.uploads) == ("unklar", 1)
    client.post("/api/mandates/akte/paperless?name=davor.txt")  # auch von Hand nicht
    takt(2)
    assert pl.uploads == 1
    angenommen.set()  # kommt doch noch an
    for _ in range(200):
        if len(pl.docs) == 2:
            break
        time.sleep(0.01)
    takt()
    assert (u(datei="davor.txt")["zustand"], pl.uploads, len(pl.docs)) == ("vorhanden", 2, 2)


@pytest.mark.parametrize("status", [401, 403, 404, 406, 429])
def test_sicher_abgelehnte_anfrage_bleibt_vorgemerkt(client, pl, status):
    fall(client)
    upload(client)
    pl.stoerung = lambda m, p: (status, {}) if p.endswith("post_document/") else None
    takt()
    assert (u()["zustand"], u()["gesendet"], pl.uploads) == ("wartet", 0, 0)
    assert u()["fehler"] and client.get("/api/paperless/status").json()["fehler"]
    pl.stoerung = None
    takt(2)
    assert (u()["zustand"], pl.uploads) == ("vorhanden", 1)


@pytest.mark.parametrize("ort", ["/api/tasks/", "/api/documents/", "/api/trash/"])
@pytest.mark.parametrize("antwort", [
    (500, {}), (403, {}), (200, b"x"), (200, []), (200, {"count": "1", "results": []}),
    (200, {"count": 5, "results": []}), (200, {"count": 1, "results": [{"id": "x"}]}),
    (200, {"count": 1, "results": [{"id": 1, "title": ["x"]}]}), (200, {"count": -1, "results": []}),
    (200, b" " * (17 * 1024 * 1024)), "abbruch"])
def test_ohne_sichere_suche_wird_nicht_gesendet(client, pl, ort, antwort):
    fall(client)
    upload(client)
    pl.stoerung = lambda m, p: antwort if p == ort and m == "GET" else None
    takt(2)
    assert (u()["zustand"], pl.uploads) == ("wartet", 0)


def test_liste_aendert_sich_beim_blaettern(client, pl):
    import feeagent.paperless as paperless
    z = paperless.zugang()
    for n in range(25):
        pl.korb[n] = {"id": n, "title": "x", "owner": NUTZER}
    assert len(paperless._papierkorb(z)) == 25

    def stoerung(methode, pfad):
        if pfad == "/api/trash/" and sum(a[1] == pfad for a in pl.anfragen) % 3 == 2:
            pl.korb.pop(0, None)
    pl.anfragen.clear()
    pl.stoerung = stoerung
    with pytest.raises(paperless.PaperlessFehler, match="geändert"):
        paperless._papierkorb(z)


@pytest.mark.parametrize("zustand", ["wartet", "gesendet", "unklar", "vorhanden", "abgelehnt",
                                     "gesperrt"])
@pytest.mark.parametrize("kopie", [True, False])
def test_neustart_und_alte_sicherung_in_jedem_zustand(client, pl, zustand, kopie):
    """Egal welcher Zustand gespeichert ist: Eine vorhandene Kopie wird nie verdoppelt."""
    import feeagent.db as db
    fall(client)
    upload(client)
    summe = hashlib.sha256(b"Erfundener Text").hexdigest()
    with db.conn() as c:
        c.execute("UPDATE uebergaben SET zustand=?, gesendet=?, sha256=?, paperless_id=1",
                  (zustand, 0 if zustand in ("wartet", "gesperrt") else int(time.time()) - 5, summe))
    if kopie:
        pl.doc(u()["fee_id"], summe=summe)
    db._bereit.clear()  # wie nach einem Neustart
    import feeagent.paperless as paperless
    paperless.abgleich_starten()
    takt(3)
    assert pl.uploads == (zustand == "wartet" and not kopie) and len(pl.docs) == (
        kopie or zustand == "wartet")
    if kopie:
        assert u()["zustand"] == "vorhanden" and u()["paperless_id"] in pl.docs
    elif zustand == "vorhanden":
        assert u()["hinweis"] == "Die Kopie fehlt in Paperless"


@pytest.mark.parametrize("wann", ["vor", "nach"])
def test_absturz_beim_senden(client, pl, monkeypatch, wann):
    """Absturz direkt vor oder nach dem Senden, also vor jedem weiteren Datenbankeintrag."""
    import feeagent.paperless as paperless
    echt = paperless._anfrage

    class Absturz(BaseException):
        pass

    def anfrage(z, methode, pfad, *a, **k):
        if pfad.endswith("post_document/"):
            if wann == "nach":
                echt(z, methode, pfad, *a, **k)
            raise Absturz
        return echt(z, methode, pfad, *a, **k)
    fall(client)
    upload(client)
    monkeypatch.setattr(paperless, "_anfrage", anfrage)
    with pytest.raises(Absturz):
        takt()
    assert u()["zustand"] == "gesendet"
    monkeypatch.setattr(paperless, "_anfrage", echt)
    takt(3)
    assert pl.uploads == (wann == "nach")
    assert u()["zustand"] == ("vorhanden" if wann == "nach" else "gesendet")
    altern(STUNDE + 60)
    takt(2)
    assert pl.uploads == (wann == "nach")
    assert u()["zustand"] == ("vorhanden" if wann == "nach" else "unklar")


def test_aufgabe_haengt_oder_geht_verloren(client, pl):
    fall(client)
    upload(client)
    pl.ergebnis = "pending"
    takt(2)
    assert u()["zustand"] == "gesendet"
    altern(25 * STUNDE)
    takt(2)
    assert u()["zustand"] == "unklar" and pl.uploads == 1
    pl.tasks.clear()  # Paperless verliert seine Aufgabenliste
    takt(2)
    assert u()["zustand"] == "unklar" and pl.uploads == 1
    pl.doc(u()["fee_id"], summe=u()["sha256"])
    takt()
    assert u()["zustand"] == "vorhanden"


def test_abgebrochene_verarbeitung(client, pl):
    """Nach einem Absturz von Paperless bleibt die Aufgabe für immer „started“ (gemessen)."""
    from datetime import datetime, timedelta, timezone
    fall(client)
    upload(client)
    pl.ergebnis = "started"
    takt()
    pl.tasks[0]["date_started"] = datetime.now(timezone.utc).isoformat()
    altern(2 * STUNDE)
    takt(2)
    assert u()["zustand"] == "gesendet"
    pl.tasks[0]["date_started"] = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
    takt()
    assert u()["zustand"] == "abgelehnt" and "abgebrochen" in u()["fehler"]
    # Auch ein Löschauftrag wartet nicht ewig darauf
    loeschen(client)
    takt()
    assert auftraege()[0]["geloescht"]


# ---------------------------------------------------------------- Ablehnung und Prüfung

def test_ablehnung_sichtbar_gekuerzt_und_neu_moeglich(client, pl):
    fall(client)
    upload(client, b"<r/>", "rechnung.xml")
    pl.ergebnis = "failure"
    takt(2)
    d = client.get("/api/mandates/akte/dokumente").json()[0]
    assert d["paperless"]["text"] == ("Original gespeichert, Paperless hat es abgelehnt: "
                                      "Profil <b>BASIC</b> nicht erlaubt …")
    assert client.get("/api/mandates/akte/dokumente/rechnung.xml").content == b"<r/>"
    assert client.get("/api/paperless/status").json()["probleme"][0]["mandate"] == "akte"
    alt = u(datei="rechnung.xml")["fee_id"]
    takt(3)
    assert pl.uploads == 1
    pl.ergebnis = "success"
    assert client.post("/api/mandates/akte/paperless?name=rechnung.xml").status_code == 200
    # Taucht die alte doch noch auf, wird sie gelöscht: Für sie gibt es einen Auftrag
    spaet = pl.doc(alt)
    takt(3)
    assert u(datei="rechnung.xml")["zustand"] == "vorhanden" and u(datei="rechnung.xml")["fee_id"] != alt
    assert spaet not in pl.docs and not pl.korb and len(pl.docs) == 1


@pytest.mark.parametrize("status", [400, 413, 415])
def test_direkte_ablehnung(client, pl, status):
    fall(client)
    upload(client)
    pl.stoerung = lambda m, p: (status, {"document": ["Typ\u0007 nicht erlaubt " + "x" * 5000 + TOKEN]}) \
        if p.endswith("post_document/") else None
    takt()
    assert u()["zustand"] == "abgelehnt" and "nicht erlaubt" in u()["fehler"]
    assert len(u()["fehler"]) <= 300 and TOKEN not in u()["fehler"]


@pytest.mark.parametrize("aenderung,grund", [
    ({"owner": 1}, "Besitzer"), ({"owner": None}, "Besitzer"), ({"title": "anders"}, "Titel"),
    ({"custom_fields": []}, "Feld"), ({"custom_fields": ["x"]}, "Feld"), ({"summe": "0" * 64}, "Prüfsumme")])
def test_erst_nach_der_pruefung_vorhanden(client, pl, aenderung, grund):
    fall(client)
    upload(client)
    takt()
    list(pl.docs.values())[0].update(aenderung)
    takt(2)
    assert u()["zustand"] == "unklar" and grund in u()["fehler"]
    assert pl.uploads == len(pl.docs) == 1 and not pl.korb


def test_mehrere_kopien_und_papierkorb_werden_gemeldet(client, pl):
    fall(client)
    upload(client)
    takt()
    i = pl.doc(u()["fee_id"], summe=u()["sha256"])
    takt()
    assert u()["zustand"] == "unklar" and "mehrere" in u()["fehler"] and len(pl.docs) == 2
    pl.docs.pop(i)
    d = list(pl.docs)[0]
    pl.korb[d] = pl.docs.pop(d)
    takt()
    assert "Papierkorb" in u()["fehler"] and pl.korb and pl.uploads == 1


def test_problemfall_haelt_andere_nicht_auf(client, pl):
    fall(client)
    upload(client, name="a.txt")
    takt()
    kaputt = list(pl.docs)[0]
    pl.stoerung = lambda m, p: (500, {}) if p == f"/api/documents/{kaputt}/metadata/" else None
    upload(client, name="b.txt")
    takt(3)
    assert u(datei="a.txt")["zustand"] == "gesendet" and u(datei="b.txt")["zustand"] == "vorhanden"


def test_verknuepfungen_und_fremde_dateien_nie_senden(client, pl, tmp_path, monkeypatch):
    import feeagent.agent as agent
    import feeagent.db as db
    import feeagent.paperless as paperless
    geheim = tmp_path / "geheim.txt"
    geheim.write_text("aussen")
    for slug in ("datei", "eingang", "ordner"):
        fall(client, slug)
        assert upload(client, slug=slug).status_code == 200
    p = agent.mandate_path("datei") / "eingang" / "brief.txt"
    p.unlink()
    p.symlink_to(geheim)
    draussen = tmp_path / "draussen"
    (draussen / "eingang").mkdir(parents=True)
    (draussen / "eingang" / "brief.txt").write_text("aussen")
    agent.mandate_path("eingang").joinpath("eingang").rename(tmp_path / "weg")
    agent.mandate_path("eingang").joinpath("eingang").symlink_to(draussen / "eingang")
    agent.mandate_path("ordner").rename(tmp_path / "weg2")
    agent.mandate_path("ordner").symlink_to(draussen)
    with db.conn() as c:
        c.execute("INSERT INTO uebergaben(fee_id,mandate,datei,zustand,zugang,erstellt) "
                  "VALUES('fee-x','datei','../MANDAT.md','wartet',?,1)", (KENNUNG,))
    takt()
    assert pl.uploads == 0
    assert {u("datei")["zustand"], u("eingang")["zustand"], u("ordner")["zustand"],
            u("datei", "../MANDAT.md")["zustand"]} == {"gesperrt"}
    fall(client, "gross")
    monkeypatch.setattr(paperless, "MAX_DATEI", 10)
    upload(client, slug="gross")
    takt()
    assert u("gross")["zustand"] == "gesperrt" and pl.uploads == 0


def test_fester_schnappschuss(client, pl, monkeypatch):
    """Gesendet wird genau der geprüfte Inhalt, auch wenn sich die Datei danach ändert."""
    import feeagent.agent as agent
    fall(client)
    upload(client, b"<r>gut</r>", "r.xml")
    p = agent.mandate_path("akte") / "eingang" / "r.xml"

    def stoerung(methode, pfad):
        if pfad == "/api/tasks/":
            p.write_bytes(b'<!DOCTYPE r SYSTEM "x"><r/>')
    pl.stoerung = stoerung
    takt(2)
    assert pl.hochgeladen[0]["datei"] == b"<r>gut</r>" and u(datei="r.xml")["zustand"] == "vorhanden"
    import feeagent.paperless as paperless
    paperless.abgleich_starten()
    takt()
    assert u(datei="r.xml")["hinweis"] == "Das Original wurde nach der Übergabe geändert"


# ---------------------------------------------------------------- XML

DTD = '<!DOCTYPE r [<!ENTITY a "b">]>'
GUT = [
    b"<r/>", b"  \n<r>x</r>", "﻿<r>ä</r>".encode(), "<r>ä</r>".encode("utf-16"),
    b'<?xml version="1.0" encoding="ISO-8859-1"?><r>\xe4</r>',
    b"Ein Brief, der mit Text beginnt", b"%PDF-1.7 <!DOCTYPE html>", b"\x89PNG\r\n\x1a\n<!DOCTYPE"]
BOESE = [
    DTD.encode() + b"<r/>", ("﻿" + DTD + "<r/>").encode(), (DTD + "<r/>").encode("utf-16"),
    (DTD + "<r/>").encode("utf-16-le"), (DTD + "<r/>").encode("utf-16-be"),
    (DTD + "<r/>").encode("utf-32"), ("<!--" + "x" * 3_000_000 + "-->" + DTD + "<r/>").encode(),
    b" " * 2_000_000 + DTD.encode() + b"<r/>",
    ('<?xml version="1.0" encoding="cp037"?>' + DTD + "<r/>").encode("cp037"),
    ('<?xml version="1.0" encoding="utf-16le"?>' + DTD + "<r/>").encode("utf-16"),
    b'<?xml version="1.0" encoding="UTF-7"?>+ADwAIQ-DOCTYPE r+AD4-<r/>',
    b'<?xml version="1.0" encoding="koi8-r"?><r/>',  # expat könnte ihn lesen
    b"<!doctype html><html></html>", b"Text davor <!DOCTYPE r><r/>",
    b"<r>", b"<r></s>", b"<" * 100, b"<r/><r/>", b"<a>" * 5000 + b"</a>" * 5000]


@pytest.mark.parametrize("name", ["r.xml", "r.txt", "r"])
@pytest.mark.parametrize("nr", range(len(BOESE)))
def test_doctype_und_unklares_xml_erreicht_paperless_nie(nr, name):
    from feeagent import xmlpruefung
    assert xmlpruefung.hindernis(name, BOESE[nr])


@pytest.mark.parametrize("nr", range(len(GUT)))
def test_gutes_wird_nicht_gesperrt(nr):
    from feeagent import xmlpruefung
    assert xmlpruefung.hindernis("r.txt", GUT[nr]) == ""
    assert bool(xmlpruefung.hindernis("r.XML", GUT[nr])) == (nr >= 5)  # .xml muss XML sein


@pytest.mark.parametrize("name", ["r.xml", "r.txt"])
def test_gesperrtes_sichtbar_und_nie_gesendet(client, pl, name):
    fall(client)
    r = upload(client, BOESE[2], name)
    assert r.status_code == 200
    if name == "r.xml":
        assert "Original ist gespeichert" in r.json()["hinweis"]
    takt(3)
    assert pl.uploads == 0 and u(datei=name)["zustand"] == "gesperrt"
    d = client.get("/api/mandates/akte/dokumente").json()[0]
    assert "nicht an Paperless gesendet" in d["paperless"]["text"]
    assert client.get(f"/api/mandates/akte/dokumente/{name}").content == BOESE[2]


XRECHNUNG = """<?xml version="1.0" encoding="UTF-8"?>
<ubl:Invoice xmlns:ubl="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2" xmlns:cbc="c">
 <cbc:IssueDate>%s</cbc:IssueDate><cbc:DueDate>%s</cbc:DueDate>
 <cbc:Note>Zahlbar innerhalb von 14 Tagen, spätestens bis 24.12.2030 &amp; ohne Abzug</cbc:Note>
 <cbc:EmbeddedDocumentBinaryObject>QUJDREVG</cbc:EmbeddedDocumentBinaryObject>
 <cbc:PayableAmount>119.00</cbc:PayableAmount></ubl:Invoice>"""


def test_xml_als_text_ohne_fristen_aus_rechnungsdaten(client):
    from datetime import date, timedelta
    fall(client)
    xml = XRECHNUNG % (date.today(), date.today() + timedelta(days=14))
    r = upload(client, xml.encode(), "rechnung.XML")
    assert r.status_code == 200 and r.json()["methode"] == "XML" and not r.json()["hinweis"]
    text = client.get("/api/mandates/akte/dokumente/rechnung.XML/text").json()["text"]
    assert "PayableAmount: 119.00" in text and "& ohne Abzug" in text and "QUJDREVG" not in text
    assert client.get("/api/mandates/akte/fristen").json() == []
    # Ausdrücklich als Frist bezeichnet: wie bisher ein ungeprüfter Vorschlag
    upload(client, b"<n><frist>2030-12-20</frist><t>mit einer Frist von 2 Wochen</t></n>", "gericht.xml")
    daten = [f["datum"] for f in client.get("/api/mandates/akte/fristen").json()]
    assert "2030-12-20" in daten and len(daten) == 2
    # Andere Dokumente verhalten sich unverändert
    upload(client, b"Termin am 21.12.2030", "brief.txt")
    assert "2030-12-21" in [f["datum"] for f in client.get("/api/mandates/akte/fristen").json()]


def test_gleicher_name_in_altem_fall_verdeckt_keine_frist(client):
    import feeagent.agent as agent
    import feeagent.db as db
    import feeagent.fristen as fristen
    fall(client)
    p = agent.mandate_path("akte")
    (p / "eingang" / "brief.xml").write_text("<x/>")
    (p / "eingang" / "brief.pdf").write_text("x")
    (p / "dokumente" / "brief.txt").write_text("Antwort bis 20.12.2030")
    assert fristen.auto_eintragen(p, "akte", db) == 1


# ---------------------------------------------------------------- Löschen

def test_loeschen_erst_nach_vollstaendiger_pruefung(client, pl):
    fall(client, "mueller")
    fall(client, "bleibt")
    upload(client, name="geheim.txt", slug="mueller")
    upload(client, slug="bleibt")
    fremd, ohne = pl.doc("fremd", owner=1), pl.doc("ohne", owner=None)
    takt(2)
    name = archivieren(client, "mueller")
    takt()
    assert len(pl.docs) == 4 and not auftraege()  # Archivieren löscht nichts
    assert client.post(f"/api/archiv/{name}/wiederherstellen").status_code == 200
    assert u("mueller", "geheim.txt")["zustand"] == "vorhanden"
    fee_id = u("mueller", "geheim.txt")["fee_id"]
    loeschen(client, "mueller")
    assert u("mueller", "geheim.txt") is None
    (a,) = auftraege()
    assert a["fee_id"] == fee_id and not a["geloescht"]
    assert "mueller" not in json.dumps(a) and "geheim" not in json.dumps(a)
    s = client.get("/api/paperless/status").json()
    assert s["loeschungen_offen"] == 1 and "Löschungen" in s["warnungen"][0]

    # Löschen im Papierkorb schlägt fehl: bleibt offen
    pl.stoerung = lambda m, p: (403, {}) if (m, p) == ("POST", "/api/trash/") else None
    takt(2)
    assert not auftraege()[0]["geloescht"] and len(pl.korb) == 1
    pl.stoerung = None
    takt()
    assert auftraege()[0]["geloescht"] and not pl.korb
    assert sorted(d["title"] for d in pl.docs.values()) == sorted(
        ["fremd", "ohne", u("bleibt")["fee_id"]])
    assert {fremd, ohne} <= set(pl.docs)
    assert not client.get("/api/paperless/status").json()["warnungen"]
    assert "mueller" not in client.get("/api/audit").text
    assert fee_id in client.get("/api/audit").text


@pytest.mark.parametrize("wo", ["docs", "korb"])
@pytest.mark.parametrize("aenderung", [{"owner": 1}, {"owner": None}, {"title": "fremd"}])
def test_falscher_besitzer_oder_titel_wird_nie_geloescht(client, pl, wo, aenderung):
    fall(client)
    upload(client)
    takt(2)
    (i,) = pl.docs
    pl.docs[i].update(aenderung)
    if wo == "korb":
        if "title" in aenderung:
            pytest.skip("Der Papierkorb kennt kein Feld: dort ist es ein fremdes Dokument")
        pl.korb[i] = pl.docs.pop(i)
    loeschen(client)
    takt(3)
    assert i in getattr(pl, wo) and not auftraege()[0]["geloescht"]
    assert not any(m in ("DELETE", "POST") and "post_document" not in p for m, p, _ in pl.anfragen)


def test_alte_nummer_zeigt_auf_fremdes_dokument(client, pl):
    """Nach einer Wiederherstellung von Paperless kann die gespeicherte Nummer fremd sein."""
    fall(client)
    upload(client)
    takt(2)
    (i,) = pl.docs
    pl.docs[i].update(title="fremd", custom_fields=[])
    loeschen(client)
    takt(2)
    assert i in pl.docs and not auftraege()[0]["geloescht"] and "Titel" in auftraege()[0]["fehler"]
    pl.docs[i]["title"] = "fee-" + "1" * 32  # gehört erkennbar zu einer anderen Übergabe
    takt()
    assert i in pl.docs and auftraege()[0]["geloescht"]


def test_fall_wird_waehrend_des_uploads_geloescht(client, pl):
    """Barriere: Der Fall verschwindet, während der Server den Upload annimmt."""
    fall(client)
    upload(client)
    pl.ergebnis = "pending"
    angekommen, geloescht = threading.Event(), threading.Event()
    pl.nach_annahme = lambda: angekommen.set() or geloescht.wait(10) and None
    t = threading.Thread(target=takt)
    t.start()
    assert angekommen.wait(10)
    loeschen(client)  # wartet nicht auf Paperless
    geloescht.set()
    t.join(10)
    (a,) = auftraege()
    assert u() is None and a["task_id"] == "task-0" and a["gesendet"] and not a["geloescht"]
    takt(2)
    assert "offene Aufgabe" in auftraege()[0]["fehler"]
    pl.fertigstellen(pl.tasks[0], "success")  # die Kopie taucht erst jetzt auf
    takt()
    assert auftraege()[0]["geloescht"] and not pl.docs and not pl.korb
    assert "akte" not in client.get("/api/audit").text


def test_spaete_kopie_ohne_aufgabe_und_nach_der_bestaetigung(client, pl):
    import feeagent.paperless as paperless
    fall(client)
    upload(client)
    pl.stoerung = lambda m, p: "abbruch" if p.endswith("post_document/") else None
    takt()
    pl.stoerung = None
    fee_id = u()["fee_id"]
    loeschen(client)
    takt(3)
    assert not auftraege()[0]["geloescht"]  # eine leere Suche beweist noch nichts
    spaet = pl.doc(fee_id)
    pl.korb[spaet] = pl.docs.pop(spaet)
    takt()
    assert not pl.korb
    altern(STUNDE + 60)
    takt()
    assert auftraege()[0]["geloescht"]
    pl.doc(fee_id)
    takt()
    assert len(pl.docs) == 1  # erledigte Aufträge laufen nicht von selbst weiter …
    paperless.abgleich_starten()
    takt(2)
    assert not pl.docs and not pl.korb and auftraege()[0]["geloescht"]  # … der Abgleich öffnet sie


def test_archiviert_waehrend_der_suche_wird_nicht_gesendet(client, pl):
    fall(client)
    upload(client)
    namen = []

    def stoerung(methode, pfad):
        if pfad == "/api/trash/" and not namen:
            namen.append(archivieren(client))
    pl.stoerung = stoerung
    takt(3)
    assert pl.uploads == 0 and u()["zustand"] == "wartet"
    client.post(f"/api/archiv/{namen[0]}/wiederherstellen")
    takt(2)
    assert u()["zustand"] == "vorhanden" and pl.uploads == 1


def test_fall_sperre_ist_bei_jeder_netzabfrage_frei(client, pl):
    import feeagent.analysen as analysen
    frei = []

    def stoerung(methode, pfad):
        frei.append(analysen.fall_sperre.acquire(timeout=2))
        analysen.fall_sperre.release()
    pl.stoerung = stoerung
    fall(client)
    upload(client)
    takt(2)
    loeschen(client)
    takt()
    assert auftraege()[0]["geloescht"] and len(frei) > 10 and all(frei)


def test_loeschauftrag_laeuft_ohne_schalter_und_bleibt_ohne_paperless_offen(client, pl, monkeypatch):
    for slug in ("eins", "zwei"):
        fall(client, slug)
        upload(client, slug=slug)
    takt(2)
    client.put("/api/paperless/aktiv", json={"aktiv": False})
    loeschen(client, "eins")
    takt()
    assert len(pl.docs) == 1 and auftraege()[0]["geloescht"]
    pl.zugang.rename(pl.zugang.with_suffix(".weg"))  # nicht mehr eingerichtet
    loeschen(client, "zwei")
    takt(2)
    s = client.get("/api/paperless/status").json()
    assert s["loeschungen_offen"] == 1 and len(pl.docs) == 1
    assert "nicht eingerichtet" in " ".join(s["warnungen"])
    pl.zugang.with_suffix(".weg").rename(pl.zugang)
    takt()
    assert not pl.docs and client.get("/api/paperless/status").json()["loeschungen_offen"] == 0


def test_anderes_paperless_wird_nie_angefasst(client, pl):
    """Ein neues, leeres Paperless darf keine Löschung bestätigen."""
    fall(client)
    upload(client)
    takt(2)
    loeschen(client)
    d = json.loads(pl.zugang.read_text())
    pl.zugang.write_text(json.dumps({**d, "kennung": "d1" * 8}))
    pl.docs.clear()
    pl.anfragen.clear()
    takt(2)
    assert not auftraege()[0]["geloescht"]
    assert {(m, p) for m, p, _ in pl.anfragen} == {("GET", f"/api/custom_fields/{FELD}/")}
    assert "anderen Paperless" in " ".join(client.get("/api/paperless/status").json()["warnungen"])
    client.put("/api/paperless/aktiv", json={"aktiv": False})
    assert client.put("/api/paperless/aktiv", json={"aktiv": True}).status_code == 409


def test_neuer_fall_erbt_nichts_und_loescht_nichts(client, pl):
    """Ordner von Hand entfernt: Die Kopie ist vielleicht die letzte. Nur melden."""
    import shutil

    import feeagent.agent as agent
    import feeagent.paperless as paperless
    fall(client)
    upload(client)
    takt(2)
    shutil.rmtree(agent.mandate_path("akte"))
    fall(client)
    assert u() is None and not auftraege()
    paperless.abgleich_starten()
    takt(2)
    assert len(pl.docs) == 1
    assert client.get("/api/paperless/status").json()["abgleich"]["ohne_zuordnung"] == 1


# ---------------------------------------------------------------- Ältere Versionen

@pytest.mark.parametrize("version", ["8423694", "913ee84"])
def test_alte_version_loescht_fall_und_auftrag_bleibt(client, pl, tmp_path, version):
    """Update, Rückkehr mit echtem altem Code, Löschen dort, wieder vor."""
    import feeagent.agent as agent
    import feeagent.db as db
    r = subprocess.run(["git", "archive", version, "feeagent", "web"], cwd=REPO, capture_output=True)
    if r.returncode:
        pytest.skip(f"Version {version} ist nicht im Git-Verlauf")
    with tarfile.open(fileobj=io.BytesIO(r.stdout)) as t:
        t.extractall(tmp_path / "alt", filter="data")
    for slug in ("weg", "bleibt"):
        fall(client, slug)
        upload(client, slug=slug)
    client.post("/api/kanzleirechnungen", files={"file": ("strom.pdf", b"%PDF-erfunden")})
    takt(2)
    fee_id = u("weg")["fee_id"]
    code = f"""
from types import SimpleNamespace as N
from feeagent import db, agent
from feeagent.app import app
from feeagent.api import faelle
assert db.__file__.startswith({str(tmp_path / "alt")!r})
req = N(state=N(user={{"user": "kanzleichef", "role": "admin"}}))
assert {{m["slug"] for m in agent.list_mandates()}} == {{"weg", "bleibt"}}
faelle.delete_mandate("weg", req, trotzdem=True)
(a,) = faelle.archiv_liste(req)  # der Kanzleiordner ist kein Archivfall
faelle.archiv_loeschen(a["name"], faelle.Loeschen(bestaetigung="weg", grund="test"), req)
for name in ("kanzlei-rechnungen", "_archiv", "_archiv/kanzlei-rechnungen", "..", "../_archiv"):
    assert not (agent.mandate_path(name) / "eingang" / "strom.pdf").exists(), name
faelle.new_mandate(faelle.MandateCreate(slug="kanzlei-rechnungen", anzeigename="Fall"), req)
faelle.new_mandate(faelle.MandateCreate(slug="weg", anzeigename="neuer Fall"), req)
"""
    r = subprocess.run([sys.executable, "-c", code], cwd=tmp_path / "alt", capture_output=True,
                       text=True, timeout=60, env={
                           **os.environ, "PYTHONPATH": str(tmp_path / "alt"),
                           "FEE_DB_PATH": str(db.DB_PATH), "FEE_MANDATE_DIR": str(agent.MANDATE_DIR)})
    assert r.returncode == 0, r.stderr
    db._bereit.clear()
    assert [(a["fee_id"], a["geloescht"]) for a in auftraege()] == [(fee_id, 0)]
    assert u("weg") is None and u("bleibt")["zustand"] == "vorhanden"
    takt()
    assert auftraege()[0]["geloescht"] and fee_id not in {d["title"] for d in pl.docs.values()}
    assert len(pl.docs) == 2
    assert client.get("/api/kanzleirechnungen/strom.pdf").content == b"%PDF-erfunden"


def test_datenbank_von_8423694_bekommt_alles(client):
    """Der vorhandene Auslöser fall_geloescht wird nicht ersetzt, deshalb gibt es einen neuen."""
    import feeagent.db as db
    with db.conn() as c:
        c.executescript("DROP TRIGGER paperless_fall_geloescht; DROP TABLE uebergaben; "
                        "DROP TABLE paperless_loeschungen;")
    db._bereit.clear()
    with db.conn() as c:
        c.execute("INSERT INTO mandate_meta(mandate) VALUES('x')")
        c.execute("INSERT INTO uebergaben(fee_id,mandate,datei,zustand,zugang,erstellt) "
                  "VALUES('fee-1','x','a','gesendet','k',1)")
    db.mandat_loeschen("x", "geloescht-1")
    assert [a["fee_id"] for a in auftraege()] == ["fee-1"]
    with db.conn() as c:  # sehr alter Fall ohne Zeile in mandate_meta
        c.execute("INSERT INTO uebergaben(fee_id,mandate,datei,zustand,zugang,erstellt) "
                  "VALUES('fee-2','y','a','wartet','k',1)")
    db.mandat_loeschen("y", "geloescht-2")
    assert [a["fee_id"] for a in auftraege()] == ["fee-1", "fee-2"]


# ---------------------------------------------------------------- Sicherung

def test_sicherungskopie_sendet_und_loescht_nie_von_selbst(client, pl, tmp_path, monkeypatch):
    import zipfile

    import feeagent.agent as agent
    import feeagent.db as db
    import feeagent.paperless as paperless
    import feeagent.sicherung as sicherung
    fall(client, "weg")
    fall(client, "neu")
    upload(client, slug="weg")
    takt(2)
    loeschen(client, "weg")
    upload(client, slug="neu")
    assert client.post("/api/kanzleirechnungen",
                       files={"file": ("strom.xml", b"<r/>")}).status_code == 200
    r = sicherung.erstellen(agent.MANDATE_DIR)
    assert db.paperless()["aktiv"] and not db.paperless()["angehalten"]  # Original unverändert
    ziel = tmp_path / "probe"
    with zipfile.ZipFile(r["datei"]) as z:
        assert "mandate/_archiv/kanzlei-rechnungen/eingang/strom.xml" in z.namelist()
        z.extractall(ziel)
    assert not any(TOKEN.encode() in p.read_bytes() for p in ziel.rglob("*") if p.is_file())
    monkeypatch.setattr(db, "DB_PATH", ziel / "feeagent.db")
    monkeypatch.setattr(agent, "MANDATE_DIR", ziel / "mandate")
    vorher = (pl.uploads, len(pl.docs))
    pl.anfragen.clear()
    takt(3)  # selbst mit gültigem Token
    assert (pl.uploads, len(pl.docs)) == vorher and not pl.anfragen
    assert client.get("/api/kanzleirechnungen/strom.xml").content == b"<r/>"
    s = client.get("/api/paperless/status").json()
    assert s["angehalten"] and not s["aktiv"] and "angehalten" in s["warnungen"][0]
    assert client.put("/api/paperless/aktiv", json={"aktiv": True}).status_code == 409
    paperless.abgleich_starten()
    takt()
    assert (pl.uploads, len(pl.docs)) == vorher
    assert client.post("/api/paperless/fortsetzen").status_code == 200
    takt()
    assert not pl.docs and pl.uploads == vorher[0]  # gelöscht ja, gesendet nein
    assert client.put("/api/paperless/aktiv", json={"aktiv": True}).status_code == 200


def test_aeltere_sicherung_nach_dem_senden(client, pl, tmp_path, monkeypatch):
    """Die Sicherung kennt die Übergabe nur als „wartet“, die Kopie gibt es aber schon."""
    import feeagent.db as db
    import feeagent.sicherung as sicherung
    fall(client)
    upload(client)
    sicherung._db_kopie(tmp_path / "alt.db")
    takt(2)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "alt.db")
    assert u()["zustand"] == "wartet"
    client.post("/api/paperless/fortsetzen")
    client.put("/api/paperless/aktiv", json={"aktiv": True})
    takt(3)
    assert u()["zustand"] == "vorhanden" and pl.uploads == len(pl.docs) == 1


def test_kanzleiordner_zaehlt_nicht_als_fall(client, pl, tmp_path):
    import shutil

    import feeagent.agent as agent
    import feeagent.autosicherung as autosicherung
    import feeagent.sicherung as sicherung
    fall(client)
    client.post("/api/kanzleirechnungen", files={"file": ("strom.pdf", b"%PDF-1")})
    assert autosicherung._fehlende_faelle() == 0
    with sicherung.arbeitsordner() as td:
        sicherung.bauen(td, agent.MANDATE_DIR, tmp_path / "s", faktor=2, streng=True)
    shutil.rmtree(agent.mandate_path("akte"))
    with sicherung.arbeitsordner() as td, pytest.raises(sicherung.SicherungsFehler, match="leer"):
        sicherung.bauen(td, agent.MANDATE_DIR, tmp_path / "s", faktor=2, streng=True)
    assert client.get("/api/archiv").json() == []
    assert client.get("/api/mandates").json() == []
    assert client.get("/api/mandates/kanzlei-rechnungen/dokumente").status_code == 404


# ---------------------------------------------------------------- Abgleich

def test_abgleich_meldet_und_aendert_nichts_in_paperless(client, pl):
    import feeagent.agent as agent
    import feeagent.paperless as paperless
    fall(client)
    namen = ("ok", "fehlt", "summe", "original", "weg", "besitzer", "doppelt", "nummer")
    for n in namen:
        upload(client, n.encode(), f"{n}.txt")
    takt(2)
    e = {n: u(datei=f"{n}.txt") for n in namen}
    del pl.docs[e["fehlt"]["paperless_id"]]
    pl.docs[e["summe"]["paperless_id"]]["summe"] = "0" * 64
    pl.docs[e["besitzer"]["paperless_id"]]["owner"] = None
    pl.doc(e["doppelt"]["fee_id"], summe=e["doppelt"]["sha256"])
    d = pl.docs.pop(e["nummer"]["paperless_id"])
    pl.docs[999] = {**d, "id": 999}
    eingang = agent.mandate_path("akte") / "eingang"
    (eingang / "original.txt").write_text("geändert")
    (eingang / "weg.txt").unlink()
    pl.doc("fee-" + "9" * 32)  # Kopie ohne Zuordnung
    pl.doc("umbenannt", feld="")
    pl.doc("fremd", owner=1)
    vorher = json.dumps(pl.docs)
    pl.anfragen.clear()
    paperless.abgleich_starten()
    takt()
    assert json.dumps(pl.docs) == vorher and not pl.korb
    assert {m for m, _, _ in pl.anfragen} == {"GET"}
    texte = {n: u(datei=f"{n}.txt")["hinweis"] for n in namen}
    assert texte == {
        "ok": "", "fehlt": "Die Kopie fehlt in Paperless", "weg": "Das Original fehlt",
        "summe": "Die Prüfsumme der Kopie in Paperless weicht ab",
        "original": "Das Original wurde nach der Übergabe geändert",
        "besitzer": "Der Besitzer der Kopie in Paperless stimmt nicht",
        "doppelt": "In Paperless gibt es mehrere Kopien", "nummer": ""}
    assert u(datei="nummer.txt")["paperless_id"] == 999
    s = client.get("/api/paperless/status").json()
    assert s["abgleich"] | {"zeit": 0} == {"zeit": 0, "fehler": "", "geprueft": 8,
                                           "auffaellig": 6, "ohne_zuordnung": 2}
    assert len(s["probleme"]) == 6 and "Unklare oder abweichende Kopien in Paperless: 6" in s["warnungen"][0]


def test_abgleich_im_archiv_taeglich_und_mit_fehler(client, pl, monkeypatch):
    import feeagent.db as db
    import feeagent.paperless as paperless
    fall(client)
    upload(client)
    takt(2)
    archivieren(client)
    paperless.abgleich_starten()
    takt()
    assert u()["hinweis"] == "" and not paperless._abgleich_faellig(db.paperless())
    for alter, faellig in ((23, False), (25, True), (-1, True)):
        db.paperless_aendern(lambda cfg: cfg.update(
            abgleich={"zeit": time.time() - alter * STUNDE, "fehler": ""}))
        assert paperless._abgleich_faellig(db.paperless()) is faellig
    pl.stoerung = lambda m, p: (200, {"kaputt": 1})
    takt()
    assert db.paperless()["abgleich"]["fehler"] and u()["hinweis"] == ""


# ---------------------------------------------------------------- Suche

def test_suche_ergaenzt_ohne_doppelte_und_nur_aktive_faelle(client, pl):
    import feeagent.agent as agent
    for slug in ("eigen", "nur-dort", "archiv", "fremdtext", "nummer"):
        fall(client, slug)
        upload(client, b"Das Wort Quittenmarmelade", slug=slug)
    client.post("/api/kanzleirechnungen", files={"file": ("q.txt", b"Quittenmarmelade")})
    takt(2)
    for slug in ("nur-dort", "archiv", "nummer"):
        (agent.mandate_path(slug) / "dokumente" / "brief.txt").unlink()
    pl.docs[u("nur-dort")["paperless_id"]]["hit"] = (
        '<img src=x onerror=alert(1)>…<span class="match">Quitten</span> &lt;b&gt;&amp; '
        + TOKEN + "x" * 500)
    (agent.mandate_path("fremdtext") / "dokumente" / "brief.txt").unlink()
    pl.docs[u("fremdtext")["paperless_id"]]["owner"] = 1
    pl.doc("fremd", owner=1, text="Quittenmarmelade")
    del pl.docs[u("nummer")["paperless_id"]]
    pl.doc(u("nummer")["fee_id"], text="Quittenmarmelade")  # andere Nummer als gespeichert
    archivieren(client, "archiv")
    eigene = client.get("/api/suche?q=quittenMARMELADE").json()
    assert [t["mandate"] for t in eigene] == ["eigen"]
    r = client.get("/api/suche/paperless?q=quittenMARMELADE").json()
    assert r["hinweis"] == "" and [(t["mandate"], t["datei"]) for t in r["treffer"]] == [
        ("nur-dort", "brief.txt (Paperless)")]
    k = r["treffer"][0]["kontext"]
    assert k.startswith("…Quitten <b>& …xxx") and len(k) <= 200 and TOKEN not in k
    assert client.get("/api/suche/paperless?q=qu").json()["treffer"] == []
    client.put("/api/paperless/aktiv", json={"aktiv": False})
    pl.anfragen.clear()
    assert client.get("/api/suche/paperless?q=Quitten").json() == {"treffer": [], "hinweis": ""}
    assert not pl.anfragen


def test_suche_bei_ausfall_schnell_mit_hinweis(client, pl, monkeypatch):
    import feeagent.paperless as paperless
    fall(client)
    upload(client)
    monkeypatch.setattr(paperless, "SUCHE_S", 0.2)
    ende = threading.Event()
    pl.stoerung = lambda m, p: ende.wait(10) and None
    antworten = []
    faeden = [threading.Thread(target=lambda: antworten.append(paperless.suche("Erfundener")))
              for _ in range(8)]
    start = time.monotonic()
    for t in faeden:
        t.start()
    for t in faeden:
        t.join(10)
    assert time.monotonic() - start < 5
    assert len(antworten) == 8 and all("antwortet gerade nicht" in a["hinweis"] for a in antworten)
    assert [t["mandate"] for t in client.get("/api/suche?q=Erfundener").json()] == ["akte"]
    ende.set()


def test_antwort_in_kleinen_stuecken_hat_eine_gesamtzeit():
    import feeagent.paperless as paperless

    class Langsam:
        def read1(self, _):
            return b"x"
    with pytest.raises(paperless.PaperlessFehler, match="langsam"):
        paperless._lesen(Langsam(), time.monotonic() + 0.05)


# ---------------------------------------------------------------- Zugang, Rechte, Geheimnisse

@pytest.mark.parametrize("url", ["", "file:///etc/passwd", "ftp://x", "http://a@b", "http://x/pfad",
                                 "http://x?y", "http://x#y", "http:// x", "http://x\n"])
def test_nur_einfache_adressen(client, pl, monkeypatch, url):
    import feeagent.paperless as paperless
    monkeypatch.setenv("FEE_PAPERLESS_URL", url)
    with pytest.raises(paperless.PaperlessFehler):
        paperless.zugang()


@pytest.mark.parametrize("inhalt", ["", "[]", "{}", '"x"', '{"token": 1}', json.dumps(
    {"kennung": KENNUNG, "nutzer_id": True, "feld_id": FELD, "token": TOKEN}), json.dumps(
    {"kennung": KENNUNG, "nutzer_id": 1, "feld_id": FELD, "token": TOKEN + "\r\nX: y"})])
def test_kaputte_zugangsdatei(client, pl, inhalt):
    pl.zugang.write_text(inhalt)
    r = client.post("/api/paperless/test").json()
    assert r["ok"] is False and "Zugangsdatei" in r["fehler"] and TOKEN not in json.dumps(r)


@pytest.mark.parametrize("feld", [{"name": "FEE-ID", "data_type": "date"},
                                  {"name": "Anders", "data_type": "string"}, []])
def test_falsches_feld_verhindert_alles(client, pl, feld):
    fall(client)
    upload(client)
    pl.stoerung = lambda m, p: (200, feld) if "custom_fields" in p else None
    assert client.post("/api/paperless/test").json()["ok"] is False
    takt(2)
    assert pl.uploads == 0


def test_kein_proxy_keine_umleitung_und_token_nur_an_paperless(client, pl, monkeypatch):
    import feeagent.netconfig as netconfig
    fremd = Paperless()
    # „paperless“ gilt anders als 127.0.0.1 als extern: Nur dann würde der Proxy genutzt
    monkeypatch.setattr(netconfig, "endpoint_extern", lambda url: True)
    for v in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(v, raising=False)
    for v in ("http_proxy", "HTTP_PROXY", "all_proxy"):
        monkeypatch.setenv(v, f"http://127.0.0.1:{fremd.server.server_port}")
    assert client.post("/api/paperless/test").json() == {"ok": True}
    pl.stoerung = lambda m, p: (302, b"", {
        "Location": f"http://127.0.0.1:{fremd.server.server_port}/"})
    assert client.post("/api/paperless/test").json()["ok"] is False
    assert fremd.anfragen == []
    fremd.server.shutdown()
    fremd.server.server_close()


def test_token_erscheint_nirgends(client, pl, capsys):
    fall(client)
    upload(client)
    pl.ergebnis = "failure"
    takt(2)
    pl.stoerung = lambda m, p: (500, {"detail": TOKEN}, {"X-Token": TOKEN})
    takt()
    for weg in ("/api/paperless/status", "/api/export", "/api/audit", "/api/settings",
                "/api/mandates/akte/dokumente", "/api/sicherung/status",
                "/api/suche/paperless?q=Erfundener"):
        r = client.get(weg)
        assert r.status_code == 200 and TOKEN not in r.text, weg
    assert TOKEN not in client.post("/api/paperless/test").text
    assert TOKEN not in "".join(capsys.readouterr())
    daten = client.get("/api/export").json()["daten"]
    assert daten["uebergaben"][0]["mandate"] == "akte" and daten["paperless_loeschungen"] == []


def test_rechte(client, pl):
    from conftest import konto
    from feeagent import server
    fall(client)
    upload(client, name="neu.txt")
    client.post("/api/kanzleirechnungen", files={"file": ("strom.pdf", b"%PDF-1")})
    konto("anna")
    anna = TestClient(server.app, client=("10.0.0.97", 5))
    anna.post("/api/login", json={"username": "anna", "password": "test"})
    gast = TestClient(server.app, client=("10.0.0.98", 5))
    wege = [("GET", "/api/paperless/status"), ("POST", "/api/paperless/test"),
            ("PUT", "/api/paperless/aktiv"), ("POST", "/api/paperless/fortsetzen"),
            ("POST", "/api/paperless/abgleich"), ("GET", "/api/kanzleirechnungen"),
            ("GET", "/api/kanzleirechnungen/strom.pdf"),
            ("POST", "/api/kanzleirechnungen/strom.pdf/paperless"),
            ("POST", "/api/mandates/akte/paperless?name=neu.txt")]
    for c, code in ((anna, 403), (gast, 401)):
        for methode, weg in wege:
            json_ = {"aktiv": False} if weg.endswith("aktiv") else None
            assert c.request(methode, weg, json=json_).status_code == code, weg
        assert c.post("/api/kanzleirechnungen",
                      files={"file": ("x.pdf", b"x")}).status_code == code
    assert gast.get("/api/suche/paperless?q=Erfundener").status_code == 401
    # Wie die vorhandene Suche: Alle Angemeldeten sehen Treffer in aktiven Fällen
    assert anna.get("/api/suche/paperless?q=Erfundener").status_code == 200
    from feeagent.app import app
    neu = {p for p in app.openapi()["paths"] if "paperless" in p or "kanzleirechnungen" in p}
    assert neu == {"/api/paperless/status", "/api/paperless/test", "/api/paperless/aktiv",
                   "/api/paperless/fortsetzen", "/api/paperless/abgleich", "/api/suche/paperless",
                   "/api/kanzleirechnungen", "/api/kanzleirechnungen/{name}",
                   "/api/kanzleirechnungen/{name}/paperless", "/api/mandates/{slug}/paperless"}


# ---------------------------------------------------------------- Rechnungen an die Kanzlei

def test_rechnungen_an_die_kanzlei(client, pl, tmp_path):
    import feeagent.agent as agent
    weg = "/api/kanzleirechnungen"

    def hoch(name, inhalt):
        return client.post(weg, files={"file": (name, inhalt)})
    html = b"<!DOCTYPE html><script>alert(1)</script>"
    assert hoch("strom.html", html).json()["name"] == "strom.html"
    assert hoch("../../strom.xml", b"<r/>").json()["name"] == "strom_1.xml"  # nichts überschreiben
    assert hoch("strom.html", html).json()["name"] == "strom.html"  # dieselbe Datei
    assert hoch("x.pdf", b"").status_code == hoch("x" * 250, b"x").status_code == 400
    r = client.get(f"{weg}/strom.html")
    assert r.content == html and r.headers["content-type"] == "application/octet-stream"
    assert r.headers["content-disposition"].startswith("attachment")
    (agent.kanzlei_ordner() / "eingang" / "link").symlink_to(tmp_path / "paperless.json")
    assert client.get(f"{weg}/link").status_code == 404
    assert client.get(f"{weg}/..%2F..%2F..%2Ffeeagent.db").status_code == 404
    takt(2)
    liste = {r["name"]: r["paperless"]["zustand"] for r in client.get(weg).json()}
    assert liste == {"strom.html": "gesperrt", "strom_1.xml": "vorhanden"} and pl.uploads == 1
    assert {a["aktion"] for a in client.get("/api/audit").json()} >= {
        "kanzleirechnung-upload", "kanzleirechnung-abruf", "paperless-vorhanden"}
    assert client.get("/api/mandates").json() == client.get("/api/fristen").json() == []
    assert client.request("DELETE", f"{weg}/strom.html").status_code == 405
    (agent.kanzlei_ordner() / "eingang" / "strom_1.xml").unlink()
    assert {"name": "strom_1.xml", "bytes": None} == {
        k: v for k, v in client.get(weg).json()[0].items() if k in ("name", "bytes")}


def test_gleichzeitige_rechnungen_ueberschreiben_sich_nie(client, pl):
    namen, start = [], threading.Barrier(6)

    def hoch(n):
        start.wait()
        namen.append(client.post("/api/kanzleirechnungen", files={
            "file": ("gleich.pdf", b"%PDF-" + bytes([65 + n]))}).json()["name"])
    faeden = [threading.Thread(target=hoch, args=(n,)) for n in range(6)]
    for t in faeden:
        t.start()
    for t in faeden:
        t.join(20)
    assert len(set(namen)) == 6
    assert len({client.get(f"/api/kanzleirechnungen/{n}").content for n in namen}) == 6


# ---------------------------------------------------------------- Start und Einrichtung

def test_hintergrund_nur_aus_main(client, monkeypatch):
    import feeagent.paperless as paperless
    aus = subprocess.run(
        [sys.executable, "-c", "import threading, feeagent.server\n"
                               "print([t.name for t in threading.enumerate()])"],
        cwd=REPO, capture_output=True, text=True, check=True, env=dict(os.environ)).stdout
    assert "MainThread" in aus and "paperless" not in aus
    quelle = (REPO / "feeagent" / "server.py").read_text()
    assert quelle.count("paperless.starten()") == 1
    assert quelle.index("def main()") < quelle.index("paperless.starten()")

    class Ende(BaseException):
        pass
    zeiten = []

    class Wecker:
        def wait(self, s):
            zeiten.append(s)
            if len(zeiten) == 2:
                raise Ende

        def clear(self):
            pass

    def kaputt():
        raise RuntimeError("geheim")
    monkeypatch.setattr(paperless, "_wecker", Wecker())
    monkeypatch.setattr(paperless, "takt", kaputt)
    with pytest.raises(Ende):
        paperless._schleife()
    assert zeiten == [60, 60] and "geheim" not in paperless._stand["fehler"]


@pytest.mark.skipif(os.getuid() != 1000, reason="Das Skript verlangt Benutzer 1000 oder root")
def test_verbinden_skript(tmp_path):
    """Mit nachgebildetem docker: nichts anzeigen, nichts Gültiges oder Fremdes ersetzen."""
    (tmp_path / "docker" / "paperless").mkdir(parents=True)
    skript = (REPO / "docker/paperless-verbinden.sh").read_text()
    (tmp_path / "docker/paperless-verbinden.sh").write_text(skript)
    (tmp_path / "docker/paperless/zugang.py").write_text("x")
    antwort = tmp_path / "antwort"
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/docker").write_text(f'#!/bin/sh\necho "$@" >> {tmp_path}/aufrufe\ncat {antwort}\n')
    (tmp_path / "bin/docker").chmod(0o700)
    ordner = tmp_path / "geheimnisse" / "fee-agent"
    ziel = ordner / "paperless.json"

    def verbinden():
        r = subprocess.run(["sh", "docker/paperless-verbinden.sh"], cwd=tmp_path,
                           capture_output=True, text=True,
                           env={**os.environ, "PATH": f"{tmp_path}/bin:{os.environ['PATH']}"})
        assert not re.search(r"[0-9a-f]{40}", r.stdout + r.stderr)
        assert not ordner.is_dir() or {p.name for p in ordner.iterdir()} <= {"paperless.json"}
        return r.returncode

    def zeile(kennung=KENNUNG, token=TOKEN):
        return json.dumps({"kennung": kennung, "nutzer_id": 7, "feld_id": 3, "token": token}) + "\n"
    antwort.write_text(zeile())
    assert verbinden() != 0 and not ziel.exists()  # einrichten.sh fehlt noch
    ordner.mkdir(parents=True, mode=0o700)
    assert verbinden() == 0 and ziel.read_text() == zeile()
    assert ziel.stat().st_mode & 0o777 == 0o600
    vorher = ziel.stat().st_ino
    assert verbinden() == 0 and ziel.stat().st_ino == vorher  # gültig: nicht ersetzt
    for kaputt in ("", "Fehler\n", "Warnung\n" + zeile(), zeile(token="x"), zeile("d1" * 8)):
        antwort.write_text(kaputt)
        assert verbinden() != 0 and ziel.read_text() == zeile(), kaputt
    antwort.write_text(zeile(token="cd" * 20))  # derselbe Nutzer, neuer Token
    assert verbinden() == 0 and ziel.read_text() == zeile(token="cd" * 20)
    (tmp_path / "bin/docker").write_text("#!/bin/sh\necho kaputt >&2\nexit 1\n")
    assert verbinden() != 0 and ziel.read_text() == zeile(token="cd" * 20)
    ziel.rename(tmp_path / "echt")
    ziel.symlink_to(tmp_path / "echt")
    assert verbinden() != 0 and ziel.is_symlink()
    aufrufe = (tmp_path / "aufrufe").read_text()
    assert "passwort" not in aufrufe.lower() and TOKEN not in aufrufe
    assert "admin-passwort" not in skript and "set -x" not in skript
