"""Tests zu Runde 4 (Prüfbefunde): Fristen, Upload gegen Archivieren, Löschen, Schutz
archivierter Fälle, ID-Bereich, Grenzen. Alle Daten erfunden."""
import sqlite3
from datetime import date

import pytest
from conftest import konto, stammdaten


def _fall(client, slug="tf"):
    assert client.post("/api/mandates", json={"slug": slug, "anzeigename": "Mustermann ./. Beispiel GmbH"}
                       ).status_code == 200


def _nutzerin(name="anna"):
    from fastapi.testclient import TestClient
    from feeagent import server
    konto(name)
    c = TestClient(server.app, client=("10.0.0.52", 5))
    assert c.post("/api/login", json={"username": name, "password": "test"}).status_code == 200
    return c


def _zahl(sql: str) -> int:
    from feeagent import db
    with db.conn() as c:
        return c.execute(sql).fetchone()[0]


# ------------------------------------------------------------------ Fristen

def test_zwei_eigene_fristen_am_selben_tag_bleiben_beide(client):
    _fall(client)
    anfang = "Stellungnahme an das Amtsgericht Musterstadt in der Sache Mustermann: "
    assert len(anfang) > 60
    for ende in ("Klageerwiderung", "Beweisantrag"):
        r = client.post("/api/mandates/tf/fristen", json={"datum": "2099-03-01", "text": anfang + ende})
        assert r.status_code == 200 and not r.json().get("duplikat")
    assert [f["text"][-12:] for f in client.get("/api/mandates/tf/fristen").json()] == [
        "geerwiderung", "Beweisantrag"]
    # Genau dieselbe Frist noch einmal bleibt ein Duplikat
    r = client.post("/api/mandates/tf/fristen", json={"datum": "2099-03-01", "text": anfang + "Beweisantrag"})
    assert r.json()["duplikat"] and len(client.get("/api/mandates/tf/fristen").json()) == 2


def test_automatische_fristen_vergleichen_weiter_den_textanfang():
    from feeagent import db
    anfang = "auto: " + "x" * 60
    assert not db.add_frist("tf", "2099-03-01", anfang + " Umfeld A").get("duplikat")
    assert db.add_frist("tf", "2099-03-01", anfang + " Umfeld B")["duplikat"]


# ------------------------------------------------------------------ Upload gegen Archivieren

@pytest.mark.parametrize("weg", ["archiviert", "geloescht"])
def test_upload_schreibt_nichts_mehr_wenn_der_fall_inzwischen_weg_ist(client, monkeypatch, weg):
    from feeagent import ocr
    _fall(client)
    echt = ocr.process_document

    def langsam(src, ordner):
        if weg == "archiviert":  # vor dem Ablegen: die Verarbeitung scheitert am fehlenden Ordner
            assert client.delete("/api/mandates/tf").status_code == 200
            return echt(src, ordner)
        ergebnis = echt(src, ordner)  # verarbeitet, dann verschwindet der Ordner
        assert client.post("/api/mandates/tf/loeschen", json={"bestaetigung": "tf", "grund": "test"}
                           ).status_code == 200
        return ergebnis
    monkeypatch.setattr(ocr, "process_document", langsam)
    r = client.post("/api/mandates/tf/documents", data={"ordner": "1"},
                    files={"file": ("brief.txt", b"Frist zur Stellungnahme bis 15.01.2099.", "text/plain")})
    assert r.status_code == 409 and "archiviert oder gelöscht" in r.json()["detail"]
    assert _zahl("SELECT COUNT(*) FROM fristen WHERE mandate='tf'") == 0
    assert _zahl("SELECT COUNT(*) FROM datei_ordner WHERE mandate='tf'") == 0
    if weg == "geloescht":
        assert _zahl("SELECT COUNT(*) FROM ordner WHERE mandate='tf'") == 0


def test_ordner_abfrage_legt_fuer_fremden_namen_nichts_an(client):
    assert client.get("/api/mandates/gibtsnicht/ordner").status_code == 404
    assert client.get("/api/mandates/gibtsnicht/dokumente").status_code == 404
    assert _zahl("SELECT COUNT(*) FROM ordner") == 0


# ------------------------------------------------------------------ Fehler mitten im Löschen

def _kaputt(*a):
    raise sqlite3.OperationalError("gesperrt")


def test_fehler_beim_direkten_loeschen_stellt_den_fall_wieder_her(client, monkeypatch):
    from feeagent import agent, db
    _fall(client)
    monkeypatch.setattr(db, "mandat_loeschen", _kaputt)
    r = client.post("/api/mandates/tf/loeschen", json={"bestaetigung": "tf", "grund": "test"})
    assert r.status_code == 500 and "Nichts gelöscht" in r.text and "weiter aktiv" in r.text
    assert agent.mandate_path("tf").exists() and client.get("/api/archiv").json() == []
    assert [f["slug"] for f in client.get("/api/mandates").json()] == ["tf"]


def test_fehler_beim_direkten_loeschen_und_wiederherstellen_wird_ehrlich_gemeldet(client, monkeypatch):
    from feeagent import agent, db
    from feeagent.api import faelle
    _fall(client)
    monkeypatch.setattr(db, "mandat_loeschen", _kaputt)
    monkeypatch.setattr(faelle, "archiv_wiederherstellen", _kaputt)
    r = client.post("/api/mandates/tf/loeschen", json={"bestaetigung": "tf", "grund": "test"})
    assert r.status_code == 500 and "liegt jetzt im Archiv und wurde nicht gelöscht" in r.text
    assert not agent.mandate_path("tf").exists()
    assert [a["slug"] for a in client.get("/api/archiv").json()] == ["tf"]


# ------------------------------------------------------------------ archivierte Fälle

def test_archivierter_fall_ist_fuer_alle_wege_gesperrt(client):
    _fall(client)
    stammdaten(client, "tf")
    fid = client.post("/api/mandates/tf/fristen", json={"datum": "2099-01-01", "text": "Klagefrist"}).json()["id"]
    kid = client.post("/api/mandates/tf/kontakte", json={"rolle": "gegner", "name": "Beispiel GmbH"}).json()["id"]
    zid = client.post("/api/mandates/tf/zeiten", json={"datum": "2026-11-19", "minuten": 5, "text": "t"}).json()["id"]
    client.post("/api/mandates/tf/zeiten/abrechnen")
    rid = client.post("/api/mandates/tf/rechnungen", json={"stundensatz": 100}).json()["id"]
    anna = _nutzerin()
    wege = [("GET", f"rechnungen/{rid}", None), ("GET", f"rechnungen/{rid}/druck", None),
            ("GET", f"rechnungen/{rid}/xrechnung", None),
            ("POST", f"fristen/{fid}/erledigt", None), ("POST", f"fristen/{fid}/oeffnen", None),
            ("PUT", f"fristen/{fid}", {"datum": "2099-02-02", "text": "geändert"}),
            ("DELETE", f"kontakte/{kid}", None)]
    assert anna.get(f"/api/mandates/tf/rechnungen/{rid}").status_code == 200  # aktiv: lesbar
    assert client.delete("/api/mandates/tf?trotzdem=true").status_code == 200
    for methode, weg, daten in wege:
        assert anna.request(methode, f"/api/mandates/tf/{weg}", json=daten).status_code == 404, weg
    # Auch für Admins: erst wiederherstellen
    for methode, weg in (("DELETE", f"zeiten/{zid}"), ("POST", "zeiten/abrechnen"),
                         ("POST", f"rechnungen/{rid}/zahlung")):
        assert client.request(methode, f"/api/mandates/tf/{weg}").status_code == 404, weg
    from feeagent import db
    assert [(f["datum"], f["text"], f["erledigt"]) for f in db.fristen("tf")] == [("2099-01-01", "Klagefrist", 0)]
    assert len(db.kontakte("tf")) == 1 and db.rechnung(rid, "tf")["zahlstatus"] == "offen"


@pytest.mark.parametrize("methode,pfad", [
    ("POST", "/api/mandates/tf/fristen/{}/erledigt"), ("GET", "/api/mandates/tf/rechnungen/{}/druck"),
    ("GET", "/api/mandates/tf/rechnungen/{}"), ("DELETE", "/api/mandates/tf/kontakte/{}"),
    ("DELETE", "/api/mandates/tf/notes/{}"), ("DELETE", "/api/mandates/tf/zeiten/{}"),
    ("GET", "/api/mandates/tf/analysen/{}"), ("DELETE", "/api/termine/{}"),
    ("POST", "/api/unterschrift-texte/{}/deaktivieren")])
def test_riesige_id_wird_abgelehnt(client, methode, pfad):
    _fall(client)
    for wert in (10**30, 0, "abc"):
        assert client.request(methode, pfad.format(wert)).status_code == 422, wert


def test_riesige_vorschuss_id_wird_abgelehnt(client):
    _fall(client)
    assert client.post("/api/mandates/tf/rechnungen", json={"zeiten": False, "vorschuesse": [10**30]}
                       ).status_code == 422


# ------------------------------------------------------------------ Startseite

def test_heute_ueberspringt_gerade_archivierten_fall(client, monkeypatch):
    from feeagent import agent
    _fall(client, "bleibt")
    _fall(client, "geht")
    echt = agent.list_mandates

    def liste():
        faelle = echt()
        if agent.mandate_path("geht").exists():  # zwischen Auflisten und Lesen archiviert
            assert client.delete("/api/mandates/geht").status_code == 200
        return faelle
    monkeypatch.setattr(agent, "list_mandates", liste)
    r = client.get("/api/heute")
    assert r.status_code == 200 and [f["slug"] for f in r.json()["zuletzt"]] == ["bleibt"]


# ------------------------------------------------------------------ Härtung

def test_grosse_anfragen_nur_auf_upload_wegen(client):
    from feeagent import schutz
    gross = schutz.MAX_UPLOAD + schutz.UPLOAD_RAHMEN
    for pfad in ("/api/mandates/tf/documents", "/api/mandates/tf/diktat", "/api/kanzleirechnungen"):
        assert schutz._grenze(pfad) == gross
    assert schutz._grenze("/api/mandates/tf/akte") == 2 * 1024 * 1024
    assert schutz._grenze("/api/login") == schutz.MAX_ANFRAGE
    for pfad in ("/api/mandates/tf/notes", "/api/mandates", "/api/vorlagen", "/api/documents"):
        assert schutz._grenze(pfad) == 1024 * 1024
    _fall(client)
    voll = {"typ": "notiz", "inhalt": "x" * 1024 * 1024}
    assert client.post("/api/mandates/tf/notes", json=voll).status_code == 413
    assert client.post("/api/mandates/tf/notes", json={"typ": "notiz", "inhalt": "x" * 900_000}).status_code == 200
    # Die Akte darf 200.000 Zeichen haben, auch wenn jedes vier Bytes braucht
    stand = client.get("/api/mandates/tf/akte").json()["stand"]
    assert client.put("/api/mandates/tf/akte", json={"text": "𝔄" * 200_000, "stand": stand}).status_code == 200


def test_anmeldung_raeumt_abgelaufene_sitzungen_auf(test_env):
    import time
    from feeagent import auth
    auth.SESSIONS["alt"] = {"user": "kanzleichef", "hash": "x", "bis": time.time() - 1}
    auth.SESSIONS["gueltig"] = {"user": "kanzleichef", "hash": "x", "bis": time.time() + 60}
    assert test_env.post("/api/login", json={"username": "kanzleichef", "password": "test"}).status_code == 200
    assert "alt" not in auth.SESSIONS and "gueltig" in auth.SESSIONS and len(auth.SESSIONS) == 2


def test_meldung_nennt_kurzname_und_fall(client):
    _fall(client)
    r = client.post("/api/mandates", json={"slug": "tf", "anzeigename": "Noch einmal"})
    assert r.status_code == 409
    assert r.json()["detail"] == "Dieser Kurzname ist schon vergeben (auch archivierte Fälle zählen)"
    assert client.get("/api/mandates/gibtsnicht").json()["detail"] == "Fall nicht gefunden"
