"""FEE-Agent Test-Fixtures: isolierte DB + Mandatsverzeichnis + Admin kanzleichef/test."""
import os
import sys
import tempfile
from pathlib import Path

# Vor jedem feeagent-Import: Tests dürfen nie echte Kanzleidaten berühren
_TMP = tempfile.TemporaryDirectory(prefix="fee-test-")
os.environ["HOME"] = _TMP.name
os.environ["FEE_DB_PATH"] = _TMP.name + "/feeagent.db"
os.environ["FEE_MANDATE_DIR"] = _TMP.name + "/mandate"
os.environ["FEE_HOST_IP"] = "10.0.0.2"  # unabhängig vom Netz des Rechners
# Echter KoSIT-Validator nur in test_kosit.py, sonst bleibt alles „ungeprüft“
KOSIT = (os.environ.pop("FEE_KOSIT_JAR", ""), os.environ.pop("FEE_KOSIT_KONF", ""))

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture()
def test_env(tmp_path, monkeypatch):
    import feeagent.db as db
    import feeagent.agent as agent
    import feeagent.auth as auth

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "feeagent.db")
    db.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(agent, "MANDATE_DIR", tmp_path / "mandate")
    agent.MANDATE_DIR.mkdir()
    # Nur hier billiger. test_konten.py prüft die echten Werte.
    monkeypatch.setattr(auth, "SCRYPT", (2**4, 8, 1))
    konto("kanzleichef", "admin")

    auth.SESSIONS.clear()
    auth._fehlversuche.clear()

    from fastapi.testclient import TestClient
    from feeagent import server
    from feeagent.api import faelle
    faelle._anfragen.clear()
    from feeagent import unterschrift
    unterschrift._versuche.clear()
    client = TestClient(server.app, client=("10.0.0.51", 5))
    return client


def konto(name, rolle="nutzer", passwort="test"):
    """Konto mit eigenem Passwort anlegen, also ohne Startpasswort."""
    import feeagent.auth as auth
    import feeagent.db as db
    hash_ = auth.passwort_hash(passwort)
    assert db.nutzer_neu(name, rolle, "x") and db.passwort_aendern(name, "x", hash_)


@pytest.fixture()
def client(test_env):
    """Eingeloggter Test-Client (kanzleichef/test)."""
    test_env.post("/api/login", json={"username": "kanzleichef", "password": "test"})
    return test_env


def hinweis_freigeben(text="Erfundener Datenschutzhinweis"):
    """Anfrageformular einschalten; liefert die hinweis_id."""
    import feeagent.db as db
    fid = db.datenschutz_neu(text, "test")
    assert db.datenschutz_freigeben(fid, "test")
    return fid


# Vollständige KI-Einstellungen: ein lokales Ziel, kein Cloud-Ziel
KI = {"endpoint": "http://localhost:8080/v1", "model": "m", "api_key": "",
      "cloud_endpoint": "", "cloud_model": "", "cloud_api_key": "", "stundensatz": ""}


KANZLEI = {"name": "Kanzlei Müller & Söhne", "strasse": "Testweg 1", "plz": "12345",
           "ort": "Musterstadt", "ansprechpartner": "Erika Muster",
           "telefon": "+49 30 1234567", "email": "kanzlei@example.com",
           "iban": "DE89 3704 0044 0532 0130 00", "steuernummer": "123/456/78901",
           "ust_id": "DE123456789", "steuer": "19", "zahlungsziel": 14}
EMPFAENGER = {"name": "Käufer <GmbH>", "strasse": "Beispielallee 2", "plz": "54321",
              "ort": "Beispielort", "email": "rechnung@example.org"}


def stammdaten(client, slug, **kanzlei):
    """Erfundene Pflichtangaben für Rechnungen."""
    assert client.put("/api/kanzlei", json={**KANZLEI, **kanzlei}).status_code == 200
    assert client.put(f"/api/mandates/{slug}/empfaenger", json=EMPFAENGER).status_code == 200
