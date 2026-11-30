"""Tests zu Runde 2: Dokumente, Akte, Fristen, Kalender, Sicherung, Portal, Schutz."""
import sqlite3
import time
import zipfile
from datetime import date

import pytest
from conftest import KI
from fastapi.testclient import TestClient


def _mandat(client, slug="tf"):
    assert client.post("/api/mandates", json={"slug": slug, "anzeigename": "T"}).status_code == 200


def _upload(client, name="brief.txt", inhalt=b"Hallo Welt", slug="tf"):
    return client.post(f"/api/mandates/{slug}/documents", files={"file": (name, inhalt, "text/plain")})


def _anna(client, monkeypatch):
    import feeagent.auth as auth
    from feeagent import server
    monkeypatch.setattr(auth, "pam_check", lambda u, p: p == "test")
    client.post("/api/users", json={"username": "anna", "role": "nutzer"})
    c = TestClient(server.app, client=("10.0.0.52", 5))
    assert c.post("/api/login", json={"username": "anna", "password": "test"}).status_code == 200
    return c


# ---------------------------------------------------------------- Schutz

def test_security_header_auch_bei_fehlern(test_env):
    for pfad in ("/", "/api/mandates", "/portal/x"):
        h = test_env.get(pfad).headers
        assert "frame-ancestors 'none'" in h["content-security-policy"]
        assert h["x-content-type-options"] == "nosniff"
        assert h["referrer-policy"] == "no-referrer"
        assert h["cache-control"] == "no-store"


def test_fremde_herkunft_abgelehnt(client):
    daten = {"slug": "x", "anzeigename": "X"}
    for origin in ("http://boese.example", "http://testserver:9999", "null"):
        assert client.post("/api/mandates", json=daten,
                           headers={"Origin": origin}).status_code == 403
    assert client.post("/api/mandates", json=daten,
                       headers={"Origin": "http://testserver"}).status_code == 200


def test_upload_grenze(client, monkeypatch):
    from feeagent import schutz
    _mandat(client)
    monkeypatch.setattr(schutz, "MAX_UPLOAD", 100)
    assert _upload(client, inhalt=b"x" * 101).status_code == 413
    assert _upload(client, inhalt=b"x" * 100).status_code == 200
    monkeypatch.setattr(schutz, "UPLOAD_RAHMEN", 0)
    assert client.post("/api/anfrage", content=b"x" * 500).status_code == 413


def test_mandatsanfragen_begrenzt(test_env):
    from conftest import hinweis_freigeben
    daten = {"name": "A", "anliegen": "x", "hinweis_id": hinweis_freigeben()}
    codes = [test_env.post("/api/anfrage", json=daten).status_code
             for _ in range(6)]
    assert codes == [200] * 5 + [429]


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://x/v1", "http://", "quatsch"])
def test_endpoint_nur_http(client, url):
    for pfad, s in (("/api/settings", {**KI, "endpoint": url}),
                    ("/api/settings", {**KI, "cloud_endpoint": url, "cloud_model": "m"}),
                    *((p, {"slot": slot, "endpoint": url, "model": "m"})
                      for p in ("/api/models", "/api/test") for slot in ("lokal", "cloud"))):
        assert client.post(pfad, json=s).status_code == 400


def test_cloud_modell_braucht_bestaetigung(client, monkeypatch):
    import feeagent.agent as agent
    import feeagent.db as db
    monkeypatch.setattr(agent, "llm_chat", lambda *a, **k: "ok")
    _mandat(client)
    frage = {"frage": "x"}
    for url, extern in (("https://api.mistral.ai/v1", True), ("http://8.8.8.8/v1", True),
                        ("http://localhost:1234/v1", False), ("http://10.0.0.5:80/v1", False),
                        ("http://ollama:11434/v1", True)):  # nur mit FEE_LOKALE_HOSTS lokal
        # Alte Einstellungen mit nur einem Ziel: extern landet nie im lokalen Ziel
        db.set_settings({"endpoint": url, "model": "m"})
        s = client.get("/api/settings").json()
        assert (s["endpoint"], s["cloud_endpoint"]) == (("", url) if extern else (url, "")), url
        r = client.post("/api/mandates/tf/analysen", json=frage)
        assert r.status_code == (409 if extern else 202), url
        while db.analyse_aktiv("tf"):
            time.sleep(0.01)
    cloud = {"endpoint": "https://api.mistral.ai/v1", "modell": "m"}
    client.post("/api/settings", json={**KI, "cloud_endpoint": cloud["endpoint"],
                                       "cloud_model": "m"})
    frage["ziel"] = "cloud"
    # Bestätigung ohne Freigabe reicht nicht, Freigabe ohne Bestätigung auch nicht
    assert client.post("/api/mandates/tf/analysen",
                       json={**frage, "extern_ok": True}).status_code == 409
    r = client.post("/api/mandates/tf/ki-freigabe", json={
        **cloud, "bestaetigt": True, "nachweis": "Vermerk vom 1.1."})
    assert r.status_code == 200
    frage["freigabe_id"] = r.json()["id"]
    assert client.post("/api/mandates/tf/analysen", json=frage).status_code == 409
    assert client.post("/api/mandates/tf/analysen",
                       json={**frage, "extern_ok": True}).status_code == 202
    while db.analyse_aktiv("tf"):
        time.sleep(0.01)


def test_protokoll_login_und_nur_admin_global(client, monkeypatch):
    client.post("/api/login", json={"username": "geheimes-passwort", "password": "x"})
    anna = _anna(client, monkeypatch)
    log = client.get("/api/audit").json()
    assert {"login", "login-fehlgeschlagen", "nutzer-registrieren"} <= {a["aktion"] for a in log}
    assert "geheimes-passwort" not in str(log)
    assert anna.get("/api/audit").status_code == 403
    assert anna.get("/api/audit?mandate=tf").status_code == 403
    assert client.get("/api/audit?mandate=tf").status_code == 200


# ---------------------------------------------------------------- Portal

def test_portal_zeigt_nichts_internes(client):
    import feeagent.agent as agent
    import feeagent.db as db
    _mandat(client)
    (agent.MANDATE_DIR / "tf" / "MANDAT.md").write_text(
        "# MANDAT: tf\n\n## Sachverhalt\n\nUnfall\n\n## Offene Punkte\n\nSTRATEGIE\n")
    client.post("/api/mandates/tf/notes", json={"typ": "notiz", "inhalt": "INTERN"})
    db.add_frist("tf", "2027-01-01", "auto: DOKUMENTAUSZUG")
    client.post("/api/mandates/tf/fristen",
                json={"datum": "2027-02-01", "text": "Klage", "vorfrist_tage": 7})
    seite = client.get(client.post("/api/mandates/tf/portal").json()["url"]).text
    assert "Unfall" in seite and "Klage" in seite
    for intern in ("INTERN", "STRATEGIE", "DOKUMENTAUSZUG", "Vorfrist"):
        assert intern not in seite


def test_portal_ablauf_und_widerruf(client):
    import feeagent.db as db
    _mandat(client)
    url = client.post("/api/mandates/tf/portal").json()["url"]
    with db.conn() as c:
        c.execute("UPDATE portal SET bis=1")
    assert client.get(url).status_code == 404
    neu = client.post("/api/mandates/tf/portal").json()
    assert neu["url"] != url and neu["gueltig_bis"] > date.today().isoformat()
    assert client.delete("/api/mandates/tf/portal").status_code == 200
    assert client.get(neu["url"]).status_code == 404


def test_alte_datenbank_wird_migriert(tmp_path, monkeypatch):
    """Alte Portal-Links ohne Ablaufdatum gelten nach dem Update nicht mehr."""
    import feeagent.db as db
    pfad = tmp_path / "alt.db"
    with sqlite3.connect(pfad) as c:
        c.executescript(
            "CREATE TABLE portal(mandate TEXT PRIMARY KEY, token TEXT NOT NULL);"
            "INSERT INTO portal VALUES('m','alt');"
            "CREATE TABLE fristen(id INTEGER PRIMARY KEY AUTOINCREMENT, mandate TEXT NOT NULL,"
            " datum TEXT NOT NULL, text TEXT NOT NULL, erledigt INTEGER DEFAULT 0);"
            "INSERT INTO fristen(mandate,datum,text) VALUES('m','2027-01-01','alt');")
    monkeypatch.setattr(db, "DB_PATH", pfad)
    db.init()
    db.init()
    assert db.portal_mandat("alt") is None
    assert db.fristen("m")[0]["text"] == "alt"


# ---------------------------------------------------------------- Fristen

def test_frist_aendern_mit_vorfrist_und_wieder_oeffnen(client):
    _mandat(client)
    fid = client.post("/api/mandates/tf/fristen", json={
        "datum": "2027-03-15", "text": "Klage", "vorfrist_tage": 7}).json()["id"]
    url = f"/api/mandates/tf/fristen/{fid}"
    assert client.put(url, json={"datum": "2027-03-10", "text": "Klage neu"}).status_code == 200
    assert [(f["datum"], f["text"]) for f in client.get("/api/mandates/tf/fristen").json()] == [
        ("2027-03-03", "⏰ Vorfrist (7 T. vor): Klage neu"), ("2027-03-10", "Klage neu")]
    assert client.put(url, json={"datum": "2027-02-31", "text": "x"}).status_code == 400
    assert client.put("/api/mandates/tf/fristen/999",
                      json={"datum": "2027-01-01", "text": "x"}).status_code == 404
    client.post(url + "/erledigt")
    assert client.post(url + "/oeffnen").status_code == 200
    assert not any(f["erledigt"] for f in client.get("/api/mandates/tf/fristen").json())
    log = client.get("/api/audit?mandate=tf").json()
    assert any(a["aktion"] == "frist-aendern" and "2027-03-15" in a["detail"]
               and "2027-03-10" in a["detail"] for a in log)


def test_gepruefte_auto_frist_kommt_nicht_doppelt_zurueck(client):
    _mandat(client)
    _upload(client, inhalt=b"Zahlung bis 15.03.2099")
    f = client.get("/api/mandates/tf/fristen").json()[0]
    for datum, text in (("2099-03-14", "Zahlung"), ("2099-03-13", "Zahlung geprüft")):
        client.put(f"/api/mandates/tf/fristen/{f['id']}", json={"datum": datum, "text": text})
    _upload(client, "zweiter.txt", b"ohne Frist")
    assert [x["datum"] for x in client.get("/api/mandates/tf/fristen").json()] == ["2099-03-13"]


@pytest.mark.parametrize("text,erwartet", [
    ("Zahlung bis 15.03.27.", {"2027-03-15"}),
    ("Widerspruch innerhalb von 2 Wochen (Zugang: 01.12.26).", {"2026-12-01", "2026-12-15"}),
    ("Server 10.1.2.30, Version 1.2.30.4", set()),
])
def test_zweistellige_jahre(text, erwartet):
    from feeagent.fristen import extrahieren
    assert {f["datum"] for f in extrahieren(text, date(2026, 11, 30))} == erwartet


def test_kalender_export(client):
    _mandat(client)
    client.post("/api/mandates/tf/fristen", json={"datum": "2027-03-15", "text": "GEHEIMER GRUND"})
    fid = client.post("/api/mandates/tf/fristen",
                      json={"datum": "2027-04-15", "text": "fertig"}).json()["id"]
    client.post(f"/api/mandates/tf/fristen/{fid}/erledigt")
    titel = "Gericht; Saal 1, " + "ä" * 100 + "\nBEGIN:VEVENT"
    assert client.post("/api/termine", json={"mandate": "tf", "datum": "2027-01-10",
                                             "uhrzeit": "9:30", "titel": titel}).status_code == 200
    assert client.post("/api/termine", json={"datum": "2027-01-10", "uhrzeit": "25:00",
                                             "titel": "x"}).status_code == 400
    r = client.get("/api/kalender.ics")
    assert r.headers["content-type"].startswith("text/calendar")
    assert r.content.count(b"\r\nBEGIN:VEVENT\r\n") == 2
    assert all(len(z) <= 75 for z in r.content.split(b"\r\n"))
    text = r.text.replace("\r\n ", "")
    assert "DTSTART;VALUE=DATE:20270315" in text and "DTSTART:20270110T093000" in text
    assert r"Gericht\; Saal 1\, " in text
    assert "GEHEIMER GRUND" not in text and "20270415" not in text


# ---------------------------------------------------------------- Dokumente + Akte

def test_dokumente_liste_download_text(client):
    import feeagent.agent as agent
    _mandat(client)
    _upload(client, "Brief ä#1.txt", "Grüße".encode())
    p = agent.MANDATE_DIR / "tf" / "eingang"
    (p / "link.txt").symlink_to(agent.MANDATE_DIR / "tf" / "MANDAT.md")
    docs = client.get("/api/mandates/tf/dokumente").json()
    assert [(d["name"], d["text"]) for d in docs] == [("Brief ä#1.txt", True)]
    url = "/api/mandates/tf/dokumente/Brief%20%C3%A4%231.txt"
    r = client.get(url)
    assert r.content.decode() == "Grüße"
    assert r.headers["content-disposition"].startswith("attachment")
    assert r.headers["content-type"] == "application/octet-stream"
    assert client.get(url + "/text").json()["text"] == "Grüße"
    for boese in ("link.txt", "..%2FMANDAT.md", "%2e%2e", "fehlt.txt"):
        assert client.get(f"/api/mandates/tf/dokumente/{boese}").status_code == 404
    assert any(a["aktion"] == "dokument-abruf" for a in client.get("/api/audit?mandate=tf").json())


def test_akte_bearbeiten_mit_konfliktschutz(client):
    import feeagent.agent as agent
    _mandat(client)
    lang = "# Akte\n" + "x" * 20000
    a = client.get("/api/mandates/tf/akte").json()
    neu = client.put("/api/mandates/tf/akte", json={"text": lang, "stand": a["stand"]})
    assert neu.status_code == 200
    assert client.get("/api/mandates/tf/akte").json() == {"text": lang,
                                                          "stand": neu.json()["stand"]}
    # veralteter Stand darf neuere Änderung nicht überschreiben
    assert client.put("/api/mandates/tf/akte",
                      json={"text": "alt", "stand": a["stand"]}).status_code == 409
    versionen = list((agent.MANDATE_DIR / "tf" / "versionen").iterdir())
    assert [v.read_text() for v in versionen] == [a["text"]]


# ---------------------------------------------------------------- Suche, Archiv, Sicherung

def test_suche_findet_alles_aber_nicht_archiv(client):
    for s in ("tf", "alt"):
        _mandat(client, s)
        client.post(f"/api/mandates/{s}/notes", json={"typ": "notiz", "inhalt": "Suchwort Notiz"})
        _upload(client, inhalt=b"Suchwort Dokument", slug=s)
    client.post("/api/mandates/tf/fristen", json={"datum": "2027-01-01", "text": "SUCHWORT Frist"})
    client.post("/api/mandates/tf/kontakte", json={"rolle": "zeuge", "name": "Suchwort Zeuge"})
    client.post("/api/mandates/tf/meta", json={"aktenzeichen": "Suchwort 1/26"})
    client.post("/api/termine", json={"mandate": "tf", "datum": "2027-01-01",
                                      "titel": "Suchwort Termin"})
    client.delete("/api/mandates/alt")
    t = client.get("/api/suche?q=suchwort").json()
    assert {x["mandate"] for x in t} == {"tf"}
    assert {x["datei"] for x in t} == {"Notiz", "Frist", "Kontakt", "Aktenzeichen",
                                       "Termin", "brief.txt"}


def test_archiv_wiederherstellen(client, monkeypatch):
    _mandat(client)
    client.post("/api/mandates/tf/notes", json={"typ": "notiz", "inhalt": "bleibt"})
    client.delete("/api/mandates/tf")
    a = client.get("/api/archiv").json()
    assert [x["slug"] for x in a] == ["tf"]
    assert _anna(client, monkeypatch).get("/api/archiv").status_code == 403
    url = f"/api/archiv/{a[0]['name']}/wiederherstellen"
    assert client.post("/api/archiv/..%2F/wiederherstellen").status_code == 404
    assert client.post(url).json()["slug"] == "tf"
    assert client.get("/api/mandates/tf/notes").json()[0]["inhalt"] == "bleibt"
    assert client.get("/api/archiv").json() == []
    assert client.post(url).status_code == 404


def test_sicherung_vollstaendig_und_privat(client, monkeypatch, tmp_path):
    from pathlib import Path
    _mandat(client)
    _upload(client)
    client.post("/api/mandates/tf/notes", json={"typ": "notiz", "inhalt": "Notiz"})
    assert _anna(client, monkeypatch).post("/api/sicherung").status_code == 403
    r1, r2 = client.post("/api/sicherung").json(), client.post("/api/sicherung").json()
    assert r1["datei"] != r2["datei"]
    z = Path(r1["datei"])
    assert z.stat().st_mode & 0o077 == 0 and z.parent.stat().st_mode & 0o077 == 0
    with zipfile.ZipFile(z) as f:
        assert f.testzip() is None
        namen = set(f.namelist())
        f.extract("feeagent.db", tmp_path / "x")
    assert {"feeagent.db", "mandate/tf/MANDAT.md", "mandate/tf/eingang/brief.txt"} <= namen
    with sqlite3.connect(tmp_path / "x" / "feeagent.db") as c:
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert c.execute("SELECT inhalt FROM memory").fetchone()[0] == "Notiz"
    assert not [p for p in z.parent.iterdir() if p.suffix != ".zip"]
