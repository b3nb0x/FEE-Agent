"""Statusseite, „Was fehlt noch?“: offene Einrichtungsschritte nur für Admins, erledigte verschwinden."""
import json
import time

from conftest import KI, KANZLEI, konto

from feeagent import autosicherung, db, paperless


def _offen(client) -> str:
    r = client.get("/api/status")
    assert r.status_code == 200
    return " ".join(o["text"] + " " + o["wo"] for o in r.json()["offen"])


def test_was_fehlt_noch(client, test_env, tmp_path, monkeypatch):
    stand = tmp_path / "stand.json"
    monkeypatch.setenv("FEE_GESAMTSICHERUNG", str(stand))
    assert db.nutzer_neu("vertretung", "admin", "x")  # Startpasswort
    monkeypatch.setattr(paperless, "erreichbar", lambda *a: "")  # Paperless läuft
    offen = _offen(client)
    for teil in ("Startpasswort", "Kanzleidaten", "Bundesland", "automatische verschlüsselte",
                 "Gesamtsicherung", "Offline-Kopie", "KI ist nicht eingerichtet", "Übergabe"):
        assert teil in offen, teil

    konto("nutzerin")
    test_env.post("/api/logout")
    test_env.post("/api/login", json={"username": "nutzerin", "password": "test"})
    assert test_env.get("/api/status").status_code == 403
    test_env.post("/api/logout")
    test_env.post("/api/login", json={"username": "kanzleichef", "password": "test"})

    assert client.post("/api/users/remove", json={"username": "vertretung", "role": ""}).status_code == 200
    assert client.put("/api/kanzlei", json={**KANZLEI, "bundesland": "BY"}).status_code == 200
    assert client.post("/api/settings", json=KI).status_code == 200
    jetzt = int(time.time())
    stand.write_text(json.dumps({"format": 1, "zeit": jetzt, "offline": jetzt}))
    echt = autosicherung.status
    monkeypatch.setattr(autosicherung, "status", lambda: {**echt(), "aktiv": True})
    db.paperless_aendern(lambda c: c.update(aktiv=True))
    r = client.get("/api/status")
    assert r.json()["offen"] == [], r.json()["offen"]
    assert "api_key" not in json.dumps(r.json()["offen"])


def test_ki_fehler_ohne_technik():
    from urllib.error import HTTPError, URLError

    from feeagent.agent import ki_grund
    assert ki_grund(URLError(ConnectionRefusedError(111, "Connection refused"))).startswith("Modell nicht erreichbar")
    assert "Fehler 404" in ki_grund(HTTPError("http://x", 404, "Not Found", {}, None))
    assert ki_grund(TimeoutError("timed out")) == "Zeitgrenze überschritten"
    assert ki_grund(OSError("Datenbank gesperrt")) == "Datenbank gesperrt"
