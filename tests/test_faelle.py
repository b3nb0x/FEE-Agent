"""Fallstruktur und endgültiges Löschen aus dem Archiv."""
import sqlite3

import pytest
from conftest import konto, stammdaten


def _fall(client, slug="tf", **mehr):
    r = client.post("/api/mandates", json={"slug": slug, "anzeigename": f"Name {slug}", **mehr})
    assert r.status_code == 200, r.text


def _archiv_name(client, slug="tf", trotzdem=False):
    r = client.delete(f"/api/mandates/{slug}" + ("?trotzdem=true" if trotzdem else ""))
    assert r.status_code == 200, r.text
    return next(a["name"] for a in client.get("/api/archiv").json() if a["slug"] == slug)


def _loeschen(client, name, bestaetigung="tf", grund="test"):
    return client.request("DELETE", f"/api/archiv/{name}",
                          json={"bestaetigung": bestaetigung, "grund": grund})


def test_fall_hat_struktur_und_zahlen(client):
    _fall(client, rechtsgebiet="Mietrecht")
    client.post("/api/mandates/tf/documents", files={"file": ("a.txt", b"x", "text/plain")})
    client.post("/api/mandates/tf/fristen", json={"datum": "2099-01-01", "text": "F"})
    client.post("/api/mandates/tf/meta", json={"aktenzeichen": "1 C 1/26"})
    f = client.get("/api/mandates").json()[0]
    assert (f["anzeigename"], f["rechtsgebiet"], f["aktenzeichen"], f["status"],
            f["dokumente"], f["fristen_offen"]) == ("Name tf", "Mietrecht", "1 C 1/26",
                                                   "laufend", 1, 1)
    # Nur das gesendete Feld ändert sich
    assert client.post("/api/mandates/tf/meta", json={"status": "wartend"}).json() == {
        "aktenzeichen": "1 C 1/26", "bemerkung": "", "anzeigename": "Name tf",
        "rechtsgebiet": "Mietrecht", "status": "wartend"}
    assert client.post("/api/mandates/tf/meta", json={"status": "quatsch"}).status_code == 422


def test_alter_fall_ohne_metadaten(client):
    """Fälle von vor der Fallstruktur bleiben sichtbar."""
    import feeagent.agent as agent
    agent.create_mandate("alt", "Alt")
    (agent.MANDATE_DIR / "alt" / "ABGESCHLOSSEN").touch()
    f = client.get("/api/mandates").json()[0]
    assert (f["anzeigename"], f["rechtsgebiet"], f["status"]) == ("alt", "", "abgeschlossen")


def test_archivieren_warnt_bei_offenen_fristen(client):
    _fall(client)
    client.post("/api/mandates/tf/fristen", json={"datum": "2099-01-01", "text": "F"})
    assert client.delete("/api/mandates/tf").status_code == 409
    assert [m["slug"] for m in client.get("/api/mandates").json()] == ["tf"]
    _archiv_name(client, trotzdem=True)


def test_loeschen_entfernt_alles_aber_nur_diesen_fall(client):
    import feeagent.agent as agent
    import feeagent.db as db
    for s in ("tf", "tf2"):
        _fall(client, s, rechtsgebiet="GEHEIM-" + s)
        stammdaten(client, s)
        client.post(f"/api/mandates/{s}/notes", json={"typ": "notiz", "inhalt": "GEHEIM-" + s})
        client.post(f"/api/mandates/{s}/fristen", json={"datum": "2099-01-01", "text": "GEHEIM-" + s})
        client.post(f"/api/mandates/{s}/kontakte", json={"rolle": "zeuge", "name": "GEHEIM-" + s})
        client.post(f"/api/mandates/{s}/zeiten",
                    json={"datum": "2026-11-19", "minuten": 5, "text": "GEHEIM-" + s})
        client.post("/api/termine", json={"mandate": s, "datum": "2099-01-01", "titel": "GEHEIM-" + s})
        client.post(f"/api/mandates/{s}/documents",
                    files={"file": (f"GEHEIM-{s}.txt", b"x", "text/plain")})
    r = _loeschen(client, _archiv_name(client, trotzdem=True))
    assert r.status_code == 200, r.text
    assert list((agent.MANDATE_DIR / "_archiv").iterdir()) == []
    with sqlite3.connect(db.DB_PATH) as c:
        tabellen = [t for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        for t in tabellen:
            for zeile in c.execute(f"SELECT * FROM {t}"):
                assert "tf" not in zeile and "GEHEIM-tf" not in str(zeile).replace("GEHEIM-tf2", ""), t
        protokoll = c.execute("SELECT aktion, detail FROM audit WHERE mandate=?",
                              (r.json()["kennung"],)).fetchall()
    assert ("mandat-geloescht", "Test- oder Fehlanlage") in protokoll
    # Auch in den Datenbankdateien darf nichts zurückbleiben
    roh = b"".join(p.read_bytes() for p in db.DB_PATH.parent.glob(db.DB_PATH.name + "*"))
    assert b"GEHEIM-tf" not in roh.replace(b"GEHEIM-tf2", b"")
    # Der andere Fall ist vollständig, der Name wieder frei und leer
    assert client.get("/api/mandates/tf2/notes").json()[0]["inhalt"] == "GEHEIM-tf2"
    assert len(client.get("/api/mandates/tf2/dokumente").json()) == 1
    _fall(client)
    assert client.get("/api/mandates/tf/notes").json() == []
    assert client.get("/api/mandates/tf/fristen").json() == []


def test_loeschen_ist_abgesichert(client):
    from fastapi.testclient import TestClient
    from feeagent import server
    _fall(client)
    assert _loeschen(client, "tf").status_code == 404  # aktive Fälle nie direkt
    name = _archiv_name(client)
    assert _loeschen(client, name, bestaetigung="TF").status_code == 400
    assert _loeschen(client, name, grund="").status_code == 422
    assert _loeschen(client, "..%2F" + name).status_code == 404
    konto("anna")
    anna = TestClient(server.app, client=("10.0.0.52", 5))
    anna.post("/api/login", json={"username": "anna", "password": "test"})
    assert _loeschen(anna, name).status_code == 403
    assert len(client.get("/api/archiv").json()) == 1


@pytest.mark.parametrize("jahre,status", [(0, 409), (8, 409), (9, 200)])
def test_rechnungen_acht_jahre_geschuetzt(client, jahre, status):
    import feeagent.db as db
    from datetime import date
    _fall(client)
    stammdaten(client, "tf")
    client.post("/api/mandates/tf/zeiten", json={"datum": "2026-11-19", "minuten": 5, "text": "t"})
    client.post("/api/mandates/tf/zeiten/abrechnen")
    assert client.post("/api/mandates/tf/rechnungen", json={"stundensatz": 100}).status_code == 200
    with db.conn() as c:  # am 31.12. des 8. Folgejahres noch geschützt
        c.execute("UPDATE rechnungen SET datum=?", (f"{date.today().year - jahre}-01-01",))
    r = _loeschen(client, _archiv_name(client), grund="geprueft")
    assert r.status_code == status
    assert len(client.get("/api/archiv").json()) == (0 if status == 200 else 1)


def test_db_fehler_stellt_ordner_wieder_her(client, monkeypatch):
    import feeagent.db as db
    _fall(client)
    name = _archiv_name(client)

    def kaputt(*a):
        raise sqlite3.OperationalError("gesperrt")
    monkeypatch.setattr(db, "mandat_loeschen", kaputt)
    assert _loeschen(client, name).status_code == 500
    assert [a["name"] for a in client.get("/api/archiv").json()] == [name]


def test_gleicher_name_mehrfach_wird_nicht_geloescht(client):
    """DB-Einträge hängen am Namen: bei Doppelungen wären fremde Daten betroffen."""
    import feeagent.agent as agent
    _fall(client)
    name = _archiv_name(client)
    (agent.MANDATE_DIR / "tf").mkdir()
    assert _loeschen(client, name).status_code == 409
    (agent.MANDATE_DIR / "tf").rename(agent.MANDATE_DIR / "_archiv" / "tf-1000000000")
    assert _loeschen(client, name).status_code == 409


def _direkt(client, bestaetigung="tf", slug="tf"):
    return client.post(f"/api/mandates/{slug}/loeschen", json={"bestaetigung": bestaetigung, "grund": "test"})


def test_aktiven_fall_direkt_loeschen(client):
    from feeagent import agent
    _fall(client)
    client.post("/api/mandates/tf/fristen", json={"datum": "2099-01-01", "text": "F"})
    assert _direkt(client, "falsch").status_code == 400
    assert agent.mandate_path("tf").exists()
    r = _direkt(client)
    assert r.status_code == 200, r.text
    assert not agent.mandate_path("tf").exists()
    assert client.get("/api/archiv").json() == []
    assert client.get("/api/mandates").json() == []
    assert _direkt(client).status_code == 404


def test_direkt_loeschen_mit_rechnung_bleibt_aktiv(client):
    from feeagent import agent
    _fall(client)
    stammdaten(client, "tf")
    client.post("/api/mandates/tf/zeiten", json={"datum": "2026-11-19", "minuten": 5, "text": "t"})
    client.post("/api/mandates/tf/zeiten/abrechnen")
    assert client.post("/api/mandates/tf/rechnungen", json={"stundensatz": 100}).status_code == 200
    r = _direkt(client)
    assert r.status_code == 409 and "14b" in r.text
    # Abgelehnt: nichts archiviert, Fall weiter aktiv
    assert agent.mandate_path("tf").exists()
    assert client.get("/api/archiv").json() == []


def test_direkt_loeschen_nur_admin(client):
    _fall(client)
    from fastapi.testclient import TestClient
    from feeagent import server
    konto("anna")
    anna = TestClient(server.app, client=("10.0.0.52", 5))
    anna.post("/api/login", json={"username": "anna", "password": "test"})
    assert _direkt(anna).status_code == 403
