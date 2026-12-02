"""KoSIT-Prüfung: eigene XRechnungen und eingehende Rechnungen an die Kanzlei.

Mit echtem Validator nur, wenn java da ist und FEE_KOSIT_JAR und FEE_KOSIT_KONF beim
Start von pytest auf Validator und Konfiguration zeigen. Alle Daten sind erfunden.
"""
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest
from conftest import KOSIT, stammdaten

from feeagent import db, kosit

JAR, KONF = Path(KOSIT[0]), Path(KOSIT[1])
echt = pytest.mark.skipif(not (KOSIT[0] and shutil.which("java") and JAR.is_file()
                               and (KONF / "scenarios.xml").is_file()),
                          reason="KoSIT-Validator oder Java fehlt")


def _einschalten(monkeypatch):
    monkeypatch.setenv("FEE_KOSIT_JAR", str(JAR))
    monkeypatch.setenv("FEE_KOSIT_KONF", str(KONF))


@pytest.fixture()
def validator(monkeypatch):
    _einschalten(monkeypatch)


@pytest.fixture()
def ohne_validator(monkeypatch):
    monkeypatch.delenv("FEE_KOSIT_JAR", raising=False)
    monkeypatch.delenv("FEE_KOSIT_KONF", raising=False)


def _rechnung(client, slug="tf", **kanzlei):
    assert client.post("/api/mandates", json={"slug": slug, "anzeigename": "T"}).status_code == 200
    stammdaten(client, slug, **kanzlei)
    client.post(f"/api/mandates/{slug}/zeiten",
                json={"datum": "2026-11-19", "minuten": 90, "text": "Beratung"})
    client.post(f"/api/mandates/{slug}/zeiten/abrechnen")
    r = client.post(f"/api/mandates/{slug}/rechnungen", json={"stundensatz": 180})
    assert r.status_code == 200, r.text
    return r.json()


def _download(client, r, slug="tf"):
    a = client.get(f"/api/mandates/{slug}/rechnungen/{r['id']}/xrechnung")
    assert a.status_code == 200
    return a.content, re.search(r'filename="([^"]+)"', a.headers["content-disposition"])[1]


# ---------------------------------------------------------------- mit echtem Validator

@echt
@pytest.mark.parametrize("steuer", ["19", "klein"])
def test_eigene_rechnung_akzeptiert_und_gespeichert(client, validator, steuer):
    r = _rechnung(client, steuer=steuer)
    k = r["kosit"]
    assert k["status"] == "akzeptiert", k
    assert k["validator"] == "KoSIT Validator 1.6.3" and "XRechnung 3.0.2" in k["konfiguration"]
    assert db.rechnungen("tf")[0]["kosit"] == k
    xml, name = _download(client, r)  # nutzt das gespeicherte Ergebnis
    assert name == f"{r['nummer']}-xrechnung.xml"


def _eigene_xml(client, monkeypatch, steuer="19"):
    """XRechnung aus FEE-Agent, erstellt ohne Validator. Danach ist er eingeschaltet."""
    monkeypatch.delenv("FEE_KOSIT_JAR", raising=False)
    xml = _download(client, _rechnung(client, steuer=steuer))[0]
    _einschalten(monkeypatch)
    return xml


@echt
def test_manipulierte_summe_abgelehnt(client, monkeypatch):
    xml = _eigene_xml(client, monkeypatch)
    falsch = re.sub(rb"<ram:GrandTotalAmount>[^<]*<", b"<ram:GrandTotalAmount>9999.99<", xml)
    k = kosit.pruefen(falsch)
    assert k["status"] == "abgelehnt"
    assert "BR-CO-15" in [m["regel"] for m in k["fehler"]]
    assert all(len(m["text"]) <= kosit.MAX_TEXT for m in k["fehler"])


@echt
def test_kanzleirechnung_geprueft_und_abgelehnte_bleibt(client, monkeypatch):
    gut = _eigene_xml(client, monkeypatch, "klein")
    falsch = re.sub(rb"<ram:DuePayableAmount>[^<]*<", b"<ram:DuePayableAmount>1.00<", gut)
    a = client.post("/api/kanzleirechnungen", files={"file": ("gut.xml", gut)}).json()
    b = client.post("/api/kanzleirechnungen", files={"file": ("falsch.xml", falsch)}).json()
    assert a["kosit"]["status"] == "akzeptiert" and b["kosit"]["status"] == "abgelehnt"
    liste = {r["name"]: r for r in client.get("/api/kanzleirechnungen").json()}
    assert liste["gut.xml"]["kosit"]["status"] == "akzeptiert"
    assert liste["falsch.xml"]["kosit"]["status"] == "abgelehnt"
    assert client.get("/api/kanzleirechnungen/falsch.xml").content == falsch  # Beleg bleibt


# ---------------------------------------------------------------- ohne Java

def test_doctype_abgelehnt_ohne_validator(monkeypatch):
    monkeypatch.setattr(kosit, "verfuegbar", lambda: True)
    monkeypatch.setattr(kosit.subprocess, "run", lambda *a, **k: pytest.fail("Validator gestartet"))
    k = kosit.pruefen(b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY e SYSTEM "file:///etc/passwd">]>'
                      b"<r>&e;</r>")
    assert k["status"] == "abgelehnt" and k["fehler"][0]["regel"] == "XML"


def test_haengender_validator_wird_beendet(monkeypatch, tmp_path):
    monkeypatch.setattr(kosit, "verfuegbar", lambda: True)
    monkeypatch.setattr(kosit, "ZEIT", 1)
    echt_run = subprocess.run
    monkeypatch.setattr(kosit.subprocess, "run",
                        lambda befehl, **k: echt_run(["sleep", "30"], **k))
    k = kosit.pruefen(b"<r/>")
    assert k["status"] == "fehler" and "1 Sekunden" in k["grund"]
    assert kosit._lauf.acquire(blocking=False)  # Sperre wieder frei
    kosit._lauf.release()


def test_ohne_validator_ungeprueft(client, ohne_validator):
    assert not kosit.verfuegbar()
    r = _rechnung(client)
    assert r["kosit"]["status"] == "ungeprueft"
    assert db.rechnung(r["id"], "tf")["kosit"] is None  # nichts gespeichert
    assert _download(client, r)[1].endswith("-xrechnung-ungeprueft.xml")
    k = client.post("/api/kanzleirechnungen", files={"file": ("a.xml", b"<r/>")}).json()["kosit"]
    assert k["status"] == "ungeprueft"
    assert client.post("/api/kanzleirechnungen",
                       files={"file": ("a.pdf", b"%PDF-1")}).json()["kosit"] is None
    assert client.get("/api/status").json()["kosit"] is None


def test_status_nennt_versionen(client, monkeypatch):
    monkeypatch.setattr(kosit, "verfuegbar", lambda: True)
    monkeypatch.setattr(kosit, "versionen", lambda: {"validator": "V", "konfiguration": "K"})
    assert client.get("/api/status").json()["kosit"] == {"validator": "V", "konfiguration": "K"}


def _falsch(xml):
    return {"status": "abgelehnt", "sha256": kosit.hashlib.sha256(xml).hexdigest(),
            "fehler": [{"regel": "BR-X", "text": "erfunden"}], "warnungen": []}


def test_abgelehnte_rechnung_wird_trotzdem_angelegt(client, monkeypatch):
    aufrufe = []
    monkeypatch.setattr(kosit, "pruefen", lambda xml: aufrufe.append(1) or _falsch(xml))
    r = _rechnung(client)
    assert r["nummer"] and r["kosit"]["status"] == "abgelehnt"
    assert client.get("/api/mandates/tf/zeiten").json()["summe"]["offen_min"] == 0
    assert _download(client, r)[1] == f"{r['nummer']}-xrechnung-abgelehnt.xml"
    assert len(aufrufe) == 1  # Download nutzt das gespeicherte Ergebnis


def test_ergebnis_unveraenderlich_und_nur_fuer_genau_diese_datei(client, monkeypatch, ohne_validator):
    r = _rechnung(client)
    db.rechnung_kosit(r["id"], {"status": "akzeptiert", "sha256": "alt", "fehler": [], "warnungen": []})
    db.rechnung_kosit(r["id"], {"status": "abgelehnt", "sha256": "neu"})  # bleibt ohne Wirkung
    assert db.rechnung(r["id"], "tf")["kosit"]["sha256"] == "alt"
    with sqlite3.connect(db.DB_PATH) as c, pytest.raises(sqlite3.IntegrityError):
        c.execute("UPDATE rechnungen SET kosit='{}' WHERE id=?", (r["id"],))
    # Die Datei passt nicht mehr zum Ergebnis (z. B. neue Programmversion): neu prüfen
    assert _download(client, r)[1].endswith("-xrechnung-ungeprueft.xml")
