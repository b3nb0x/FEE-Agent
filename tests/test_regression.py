"""Regressionstests zum Audit vom 30.11.2026."""
import runpy
import xml.etree.ElementTree as ET
from datetime import date

import pytest
from conftest import KI, stammdaten
from fastapi.testclient import TestClient


def _mandat(client, slug="tf"):
    assert client.post("/api/mandates", json={"slug": slug, "anzeigename": "T"}).status_code == 200
    stammdaten(client, slug)


def _rechnung(client, slug="tf", text="t"):
    client.post(f"/api/mandates/{slug}/zeiten",
                json={"datum": "2026-11-19", "minuten": 60, "text": text})
    client.post(f"/api/mandates/{slug}/zeiten/abrechnen")
    r = client.post(f"/api/mandates/{slug}/rechnungen", json={"stundensatz": 150})
    assert r.status_code == 200, r.text
    return r.json()


def _nutzer(client, monkeypatch, name="anna"):
    """Registrierter Nicht-Admin mit eigener Sitzung."""
    import feeagent.auth as auth
    from feeagent import server
    monkeypatch.setattr(auth, "pam_check", lambda u, p: p == "test")
    client.post("/api/users", json={"username": name, "role": "nutzer"})
    c = TestClient(server.app, client=("10.0.0.52", 5))
    assert c.post("/api/login", json={"username": name, "password": "test"}).status_code == 200
    return c


# ---------------------------------------------------------------- Start

def test_echter_start_hat_alle_routen(test_env, monkeypatch):
    """python -m feeagent.server muss dieselben Routen haben wie der Import."""
    import uvicorn
    from feeagent import autosicherung, server
    gestartet, zeitplan = {}, []
    monkeypatch.setattr(autosicherung, "starten", lambda: zeitplan.append(1))
    monkeypatch.setattr(uvicorn, "run", lambda app, **k: gestartet.update(
        pfade=set(app.openapi()["paths"])))
    runpy.run_module("feeagent.server", run_name="__main__")
    assert zeitplan == [1]  # nur der echte Start startet den Zeitplan
    assert gestartet["pfade"] == set(server.app.openapi()["paths"])
    assert "/api/rvg" in gestartet["pfade"]


# ---------------------------------------------------------------- RVG

@pytest.mark.parametrize("wert,gebuehr", [
    # Anlage 2 zu § 13 RVG (BGBl. 2025 I Nr. 109)
    (500, 51.5), (500.01, 93), (1000, 93), (1500, 134.5), (2000, 176), (3000, 235.5),
    (4000, 295), (5000, 354.5), (6000, 414), (7000, 473.5), (8000, 533), (9000, 592.5),
    (10000, 652), (13000, 707), (16000, 762), (19000, 817), (22000, 872), (25000, 927),
    (30000, 1013), (35000, 1099), (40000, 1185), (45000, 1271), (50000, 1357),
    (65000, 1456.5), (80000, 1556), (95000, 1655.5), (110000, 1755), (125000, 1854.5),
    (140000, 1954), (155000, 2053.5), (170000, 2153), (185000, 2252.5), (200000, 2352),
    (230000, 2492), (260000, 2632), (290000, 2772), (320000, 2912), (350000, 3052),
    (380000, 3192), (410000, 3332), (440000, 3472), (470000, 3612), (500000, 3752),
    (500001, 3927), (550000, 3927), (550001, 4102),
])
def test_rvg_amtliche_tabelle(wert, gebuehr):
    from feeagent import rvg
    assert rvg.gebuehr(wert, 1.0)["stufe"] == gebuehr


def test_rvg_rundung_mindestgebuehr_grenzen():
    from feeagent import rvg
    assert rvg.gebuehr(500, 1.3)["betrag"] == 66.95
    assert rvg.gebuehr(1500, 0.3)["betrag"] == 40.35
    assert rvg.gebuehr(500, 0.65)["betrag"] == 33.48  # 33,475 → kaufmännisch
    assert rvg.gebuehr(500, 0.1)["betrag"] == 15      # § 13 Abs. 3
    for wert, satz in ((0, 1), (-1, 1), (float("nan"), 1), (30_000_001, 1),
                       (100, 0), (100, -1), (100, float("nan"))):
        assert rvg.gebuehr(wert, satz) is None


# ---------------------------------------------------------------- Fristen

@pytest.mark.parametrize("text,erwartet", [
    ("Bescheid vom 31.01.2027. Widerspruch innerhalb eines Monats.", "2027-02-28"),
    ("Bescheid vom 15.01.2027. Klage binnen eines Monats.", "2027-02-15"),
    ("Bescheid vom 15.01.2027. Innerhalb von 3 Monaten.", "2027-04-15"),
    ("Schreiben vom 29.02.2028. Innerhalb von 1 Jahr.", "2029-02-28"),
    ("Schreiben vom 15.11.2026. Innerhalb von 3 Monaten.", "2027-02-15"),
    ("Schreiben vom 01.12.2026. Zahlung innerhalb von 14 Tagen.", "2026-12-15"),
    ("Schreiben vom 01.12.2026. Nach 10 Tage ist Schluss.", "2026-12-11"),
    ("Urteil vom 01.12.2026. Binnen einer Frist von zwei Wochen.", "2026-12-15"),
    ("Berlin, 5. Dezember 2026. Antwort innerhalb einer Woche.", "2026-12-12"),
    ("Zahlung bis 15. März 2027.", "2027-03-15"),
])
def test_fristen_berechnung(text, erwartet):
    from feeagent.fristen import extrahieren
    assert erwartet in {f["datum"] for f in extrahieren(text, date(2026, 11, 30))}


def test_fristen_am_textende_und_stabile_basis(tmp_path, client):
    """Auch lange Dokumente ganz prüfen; erneuter Scan erzeugt keine neuen Fristen."""
    import os
    import feeagent.db as db
    from feeagent import fristen
    dok = tmp_path / "m" / "dokumente"
    dok.mkdir(parents=True)
    f = dok / "lang.txt"
    f.write_text("Antwort innerhalb von 2 Wochen. " + "x " * 40000 + " Zahlung bis 15.03.2099")
    os.utime(f, (1790000000, 1790000000))
    assert fristen.auto_eintragen(dok.parent, "m", db) == 2
    basis = date.fromtimestamp(1790000000)
    daten = {x["datum"] for x in db.fristen("m")}
    assert "2099-03-15" in daten
    assert any((date.fromisoformat(d) - basis).days == 14 for d in daten)
    assert fristen.auto_eintragen(dok.parent, "m", db) == 0


def test_ungueltiges_datum_400(client):
    _mandat(client)
    for d in ("2027-02-31", "2027-13-01", "2027-1-1"):
        assert client.post("/api/mandates/tf/fristen", json={
            "datum": d, "text": "x", "vorfrist_tage": 7}).status_code == 400
        assert client.post("/api/termine", json={"datum": d, "titel": "x"}).status_code == 400
    assert client.get("/api/mandates/tf/fristen").json() == []


def test_naechste_frist_in_mandatsliste_und_erledigt_404(client):
    _mandat(client)
    client.post("/api/mandates/tf/fristen", json={"datum": "2027-05-01", "text": "b"})
    fid = client.post("/api/mandates/tf/fristen",
                      json={"datum": "2027-04-01", "text": "a"}).json()["id"]
    assert client.get("/api/mandates").json()[0]["naechste_frist"] == "2027-04-01"
    client.post(f"/api/mandates/tf/fristen/{fid}/erledigt")
    assert client.get("/api/mandates").json()[0]["naechste_frist"] == "2027-05-01"
    assert client.post("/api/mandates/tf/fristen/9999/erledigt").status_code == 404
    assert any(a["aktion"] == "frist-erledigt"
               for a in client.get("/api/audit?mandate=tf").json())


# ---------------------------------------------------------------- Sicherheit

def test_unregistriertes_konto_abgelehnt(client, monkeypatch):
    import feeagent.auth as auth
    from feeagent import server
    monkeypatch.setattr(auth, "pam_check", lambda u, p: True)
    c = TestClient(server.app, client=("10.0.0.53", 5))
    assert c.post("/api/login", json={"username": "fremd", "password": "x"}).status_code == 401
    assert "fremd" not in client.get("/api/users").json()


def test_logout_beendet_sitzung(client):
    token = client.cookies["fee_session"]
    client.post("/api/logout")
    assert client.get("/api/me", headers={"Cookie": f"fee_session={token}"}).status_code == 401


def test_sitzung_laeuft_ab(client, monkeypatch):
    import time
    import feeagent.auth as auth
    jetzt = time.time()
    monkeypatch.setattr(auth.time, "time", lambda: jetzt + auth.SITZUNG_S + 1)
    assert client.get("/api/me").status_code == 401


def test_rolle_und_entfernen_wirken_sofort(client, monkeypatch):
    anna = _nutzer(client, monkeypatch)
    assert anna.get("/api/users").status_code == 403
    client.post("/api/users/role", json={"username": "anna", "role": "admin"})
    assert anna.get("/api/users").status_code == 200
    client.post("/api/users/remove", json={"username": "anna", "role": ""})
    assert anna.get("/api/me").status_code == 401


def test_letzter_admin_geschuetzt_und_name_geprueft(client):
    assert client.post("/api/users/remove", json={"username": "b3n", "role": ""}).status_code == 400
    assert client.post("/api/users/role",
                       json={"username": "b3n", "role": "nutzer"}).status_code == 400
    assert client.post("/api/users",
                       json={"username": "x');alert(1)//", "role": "nutzer"}).status_code == 400


def test_api_key_nur_fuer_admin_und_nicht_im_export(client, monkeypatch):
    client.post("/api/settings", json={**KI, "api_key": "GEHEIM", "stundensatz": "120,50"})
    anna = _nutzer(client, monkeypatch)
    assert "GEHEIM" not in anna.get("/api/settings").text
    assert client.get("/api/settings").json()["api_key"] == "GEHEIM"
    export = client.get("/api/export")
    assert "GEHEIM" not in export.text and "audit" in export.json()["daten"]


def test_html_wird_escaped(client):
    _mandat(client)
    boese = "<script>alert(1)</script>"
    client.post("/api/mandates/tf/fristen", json={"datum": "2027-01-01", "text": boese})
    client.post("/api/mandates/tf/notes", json={"typ": "notiz", "inhalt": boese})
    assert boese not in client.get(client.post("/api/mandates/tf/portal").json()["url"]).text
    rid = _rechnung(client, text=boese)["id"]
    assert boese not in client.get(f"/api/mandates/tf/rechnungen/{rid}/druck").text


def test_db_nur_fuer_besitzer_lesbar(client):
    import feeagent.db as db
    assert db.DB_PATH.stat().st_mode & 0o077 == 0


def test_netzmasken(monkeypatch):
    from feeagent import netconfig as n
    monkeypatch.setenv("FEE_TRUSTED_NETS", "10.20.0.0/16, 10.30.0.5/32, kaputt")
    assert n.client_allowed("10.20.99.1", "10.0.0.119")
    assert n.client_allowed("10.30.0.5", "10.0.0.119")
    assert not n.client_allowed("10.30.0.6", "10.0.0.119")
    assert not n.client_allowed("unsinn", "10.0.0.119")


# ---------------------------------------------------------------- Mandate

def test_mandat_wird_nie_ueberschrieben(client):
    import feeagent.agent as agent
    _mandat(client)
    md = agent.MANDATE_DIR / "tf" / "MANDAT.md"
    md.write_text("WICHTIG")
    assert client.post("/api/mandates",
                       json={"slug": "tf", "anzeigename": "X"}).status_code == 409
    assert md.read_text() == "WICHTIG"


def test_archiv_name_gesperrt_und_portal_widerrufen(client):
    """Neues Mandat darf keine DB-Daten eines archivierten Mandats erben."""
    _mandat(client)
    url = client.post("/api/mandates/tf/portal").json()["url"]
    client.delete("/api/mandates/tf")
    assert client.get(url).status_code == 404
    assert client.post("/api/mandates",
                       json={"slug": "tf", "anzeigename": "X"}).status_code == 409


@pytest.mark.parametrize("slug", ["..", ".", "", "_archiv"])
def test_reservierte_pfade(client, slug):
    import feeagent.agent as agent
    (agent.MANDATE_DIR / "_archiv").mkdir(exist_ok=True)
    assert not agent.mandate_path(slug).exists()


def test_zwei_anfragen_gleichzeitig(client):
    from conftest import hinweis_freigeben
    fid = hinweis_freigeben()
    a, b = (client.post("/api/anfrage",
                        json={"name": n, "anliegen": "x", "hinweis_id": fid}).json()["slug"]
            for n in ("A", "B"))
    assert a != b


def test_kollision_mandant_gegen_gegner(client):
    for s in ("alt", "neu", "drei"):
        _mandat(client, s)
    client.post("/api/mandates/alt/kontakte", json={"rolle": "mandant", "name": "MÜLLER GmbH"})
    k = client.post("/api/mandates/neu/kontakte",
                    json={"rolle": "gegner", "name": "Müller"}).json()["kollision"]
    assert k == [{"mandate": "alt", "name": "MÜLLER GmbH", "rolle": "mandant"}]
    k = client.post("/api/mandates/drei/kontakte",
                    json={"rolle": "mandant", "name": "Müller"}).json()["kollision"]
    assert {"mandate": "neu", "name": "Müller", "rolle": "gegner"} in k
    assert client.post("/api/mandates/drei/kollision?gegner=%25").json() == []


def test_aktenzeichen_kann_geleert_werden(client):
    _mandat(client)
    client.post("/api/mandates/tf/meta", json={"aktenzeichen": "1 C 1/26", "bemerkung": "B"})
    client.post("/api/mandates/tf/meta", json={"aktenzeichen": ""})
    meta = client.get("/api/mandates/tf/meta").json()
    assert (meta["aktenzeichen"], meta["bemerkung"]) == ("", "B")


# ---------------------------------------------------------------- Rechnungen

def test_rechnungsnummern_eindeutig_und_satz_aus_eingabe(client):
    _mandat(client, "a")
    _mandat(client, "b")
    ra, rb = _rechnung(client, "a"), _rechnung(client, "b")
    assert ra["nummer"] != rb["nummer"]
    assert ra["betrag"] == 150


def test_stundensatz_und_zahlstatus_validiert(client):
    basis = KI
    assert client.post("/api/settings", json={**basis, "stundensatz": "abc"}).status_code == 400
    assert client.post("/api/settings", json={**basis, "stundensatz": "120,50"}).status_code == 200
    _mandat(client)
    rid = _rechnung(client)["id"]
    url = f"/api/mandates/tf/rechnungen/{rid}/zahlung?status="
    assert client.post(url + "quatsch").status_code == 400
    assert client.post(url + "mahnung").json()["gezahlt_am"] == ""


def test_xrechnung_wohlgeformt(client):
    _mandat(client)
    rid = _rechnung(client)["id"]
    r = client.get(f"/api/mandates/tf/rechnungen/{rid}/xrechnung")
    ET.fromstring(r.text)
    assert "ungeprueft" in r.headers["content-disposition"]


# ---------------------------------------------------------------- Dokumente

def test_gleicher_name_anderer_inhalt_bleibt_erhalten(tmp_path):
    from feeagent import ocr
    md = tmp_path / "m"
    md.mkdir()
    for i, inhalt in enumerate(("eins", "zwei", "zwei")):
        d = tmp_path / str(i)
        d.mkdir()
        (d / "brief.txt").write_text(inhalt)
        assert ocr.process_document(d / "brief.txt", md)["ok"]
    for ordner in ("eingang", "dokumente"):
        assert sorted(p.read_text() for p in (md / ordner).iterdir()) == ["eins", "zwei"]


def test_upload_behaelt_dateinamen(client):
    import feeagent.agent as agent
    _mandat(client)
    client.post("/api/mandates/tf/documents",
                files={"file": ("../brief.txt", "Grüße".encode("cp1252"), "text/plain")})
    assert [p.name for p in (agent.MANDATE_DIR / "tf" / "eingang").iterdir()] == ["brief.txt"]
    assert (agent.MANDATE_DIR / "tf" / "dokumente" / "brief.txt").read_text() == "Grüße"


def test_html_mail_wird_gelesen(tmp_path):
    from email.message import EmailMessage
    from feeagent import ocr
    m = EmailMessage()
    m["Subject"] = "Frist"
    m.set_content("<style>x{}</style><p>Zahlung bis&nbsp;15.03.2027</p>", subtype="html")
    (tmp_path / "a.eml").write_bytes(bytes(m))
    md = tmp_path / "m"
    md.mkdir()
    text = ocr.process_document(tmp_path / "a.eml", md)["volltext"]
    assert "15.03.2027" in text and "<p>" not in text and "x{}" not in text


def test_ocr_fehler_wird_gemeldet(tmp_path, monkeypatch):
    """Eine nicht lesbare Seite darf nicht still fehlen (Fristen!)."""
    from feeagent import ocr

    def fake(cmd):
        if cmd[0] == "pdftoppm":
            open(cmd[-1] + "-1.png", "wb").close()
            return 0, "", ""
        return 1, "", "kaputt"
    monkeypatch.setattr(ocr, "_run", fake)
    with pytest.raises(RuntimeError):
        ocr.ocr_pdf(tmp_path / "a.pdf", tmp_path / "a.txt")


def test_bea_import_fehler_bleibt_ungelesen(tmp_path):
    from feeagent import bea
    md, inbox = tmp_path / "m", tmp_path / "in"
    (md / "eingang").mkdir(parents=True)
    inbox.mkdir()
    (inbox / "gut.eml").write_text("Subject: A\n\nText")
    (inbox / "xjustiz.xml").write_text("<x/>")
    r = bea.posteingang_importieren(md, inbox)
    assert r["neu"] == 1 and r["fehlgeschlagen"][0]["datei"] == "xjustiz.xml"
    assert sorted(p.name for p in inbox.iterdir()) == ["_gelesen_gut.eml", "xjustiz.xml"]
    (inbox / "gut.eml").write_text("Subject: B\n\nAnderer Text")  # gleicher Name, neue Nachricht
    assert bea.posteingang_importieren(md, inbox)["neu"] == 1
    assert len(list(inbox.glob("_gelesen_*"))) == 2
    assert bea.posteingang_importieren(md, inbox)["neu"] == 0


def test_bea_entwuerfe_ueberschreiben_sich_nicht(tmp_path):
    from feeagent import bea
    for t in "AB":
        bea.entwurf_erstellen(tmp_path, t, t, aktenzeichen="1 C 1/26")
    liste = bea.outbox_liste(tmp_path)
    assert {e["titel"] for e in liste} == {"A", "B"}
    assert liste[0]["aktenzeichen"] == "1 C 1/26"


def test_lange_notiz_wird_nicht_abgeschnitten(client):
    _mandat(client)
    r = client.post("/api/mandates/tf/notes", json={"typ": "notiz", "inhalt": "x" * 5000})
    assert len(r.json()["inhalt"]) == 5000


# ---------------------------------------------------------------- Workflow

def test_workflow_stoppt_bei_fehler(monkeypatch):
    import feeagent.agent as agent
    aufrufe = []

    def kaputt(*a, **k):
        aufrufe.append(1)
        raise OSError("nicht erreichbar")
    monkeypatch.setattr(agent, "llm_chat", kaputt)
    r = agent.run_workflow("x", "", {"endpoint": "", "model": ""}, darf_senden=lambda: True)
    assert r["fehler"] and r["final"] == "" and len(aufrufe) == 1


def test_haftungshinweis_immer_vollstaendig(monkeypatch):
    import feeagent.agent as agent
    monkeypatch.setattr(agent, "llm_chat", lambda *a, **k: "Schutz im Sinne des Rechtsstaats")
    r = agent.run_workflow("x", "", {"endpoint": "", "model": ""}, darf_senden=lambda: True)
    assert agent.DISCLAIMER in r["final"]
