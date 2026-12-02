"""Ordner je Fall: nur eine Zuordnung in der Datenbank, die Dateien bleiben in eingang/."""
import sqlite3

import pytest

from conftest import konto


def _fall(client, slug="tf"):
    assert client.post("/api/mandates", json={"slug": slug, "anzeigename": "Testfall"}).status_code == 200


def _hoch(client, name, ordner=None, slug="tf", inhalt=b"Erfundener Text"):
    daten = {"ordner": str(ordner)} if ordner is not None else {}
    r = client.post(f"/api/mandates/{slug}/documents", files={"file": (name, inhalt, "text/plain")},
                    data=daten)
    assert r.status_code == 200, r.text


def _baum(client, slug="tf"):
    return {o["fest"] or o["name"]: o for o in client.get(f"/api/mandates/{slug}/ordner").json()}


def _ordner_von(client, slug="tf"):
    return {d["name"]: d["ordner"] for d in client.get(f"/api/mandates/{slug}/dokumente").json()}


def _neu(client, name, eltern=None, slug="tf"):
    return client.post(f"/api/mandates/{slug}/ordner", json={"name": name, "eltern": eltern})


@pytest.fixture()
def fall(client):
    _fall(client)
    return client


def test_feste_ordner_und_altbestand_im_eingang(fall):
    from feeagent import agent
    # Altbestand: Datei liegt schon im Ordner, ohne jede Zuordnung
    (agent.mandate_path("tf") / "eingang" / "alt.txt").write_text("alt")
    baum = _baum(fall)
    assert [o["name"] for o in fall.get("/api/mandates/tf/ordner").json()] == [
        "Eingang", "Schriftverkehr", "Gericht/Behörde", "Verträge & Belege", "Rechnungen", "Papierkorb"]
    assert all(o["eltern"] is None for o in baum.values())
    assert _ordner_von(fall) == {"alt.txt": baum["eingang"]["id"]}
    assert baum["eingang"]["anzahl"] == 1
    # Mehrfacher Abruf legt nichts doppelt an
    assert len(fall.get("/api/mandates/tf/ordner").json()) == 6


def test_anlegen_umbenennen_loeschen(fall):
    baum = _baum(fall)
    r = _neu(fall, "  Gutachten  ")
    assert r.status_code == 200, r.text
    gid = r.json()["id"]
    assert _baum(fall)["Gutachten"]["eltern"] is None
    # Unterordner auch in festen Ordnern
    assert _neu(fall, "2026", baum["schriftverkehr"]["id"]).status_code == 200
    # Gleicher Name (Groß-/Kleinschreibung egal) im selben Elternordner
    assert _neu(fall, "GUTACHTEN").status_code == 400
    assert _neu(fall, "eingang").status_code == 400
    assert _neu(fall, "Gutachten", baum["schriftverkehr"]["id"]).status_code == 200
    r = fall.patch(f"/api/mandates/tf/ordner/{gid}", json={"name": "Sachverständige"})
    assert r.status_code == 200
    assert "Sachverständige" in _baum(fall)
    assert fall.patch(f"/api/mandates/tf/ordner/{gid}", json={"name": "Schriftverkehr"}).status_code == 400
    # Feste Ordner: weder umbenennen noch löschen
    for fest in ("eingang", "papierkorb"):
        oid = baum[fest]["id"]
        assert fall.patch(f"/api/mandates/tf/ordner/{oid}", json={"name": "x"}).status_code == 400
        assert fall.delete(f"/api/mandates/tf/ordner/{oid}").status_code == 400
    # Nicht leer: Datei darin → 409, Unterordner darin → 409
    _hoch(fall, "a.txt", gid)
    r = fall.delete(f"/api/mandates/tf/ordner/{gid}")
    assert r.status_code == 409 and "nicht leer" in r.json()["detail"]
    fall.post("/api/mandates/tf/dokumente/verschieben", json={"namen": ["a.txt"], "ordner": baum["eingang"]["id"]})
    uid = _neu(fall, "Unter", gid).json()["id"]
    assert fall.delete(f"/api/mandates/tf/ordner/{gid}").status_code == 409
    assert fall.delete(f"/api/mandates/tf/ordner/{uid}").status_code == 200
    assert fall.delete(f"/api/mandates/tf/ordner/{gid}").status_code == 200
    assert "Sachverständige" not in _baum(fall)
    assert fall.delete(f"/api/mandates/tf/ordner/{gid}").status_code == 404
    aktionen = [a["aktion"] for a in fall.get("/api/audit?mandate=tf").json()]
    for a in ("ordner-neu", "ordner-umbenennen", "ordner-loeschen", "dokument-verschieben"):
        assert a in aktionen


@pytest.mark.parametrize("name", ["", "   ", "x" * 61, "a/b", "a\\b", "../x", "a\nb", "a\tb", "a\x00b"])
def test_name_wird_geprueft(fall, name):
    assert _neu(fall, name).status_code == 400


def test_tiefe_hoechstens_drei_und_kein_ordner_im_papierkorb(fall):
    a = _neu(fall, "1").json()["id"]
    b = _neu(fall, "2", a).json()["id"]
    c = _neu(fall, "3", b).json()["id"]
    r = _neu(fall, "4", c)
    assert r.status_code == 400 and "3 Ebenen" in r.json()["detail"]
    assert _neu(fall, "x", _baum(fall)["papierkorb"]["id"]).status_code == 400
    assert _neu(fall, "x", 999999).status_code == 404
    assert _neu(fall, "x" * 60).status_code == 200


def test_verschieben_papierkorb_wiederherstellen(fall):
    baum = _baum(fall)
    for n in ("a.txt", "b.txt", "c.txt"):
        _hoch(fall, n, inhalt=n.encode())
    r = fall.post("/api/mandates/tf/dokumente/verschieben",
                  json={"namen": ["a.txt", "b.txt"], "ordner": baum["papierkorb"]["id"]})
    assert r.status_code == 200, r.text
    von = _ordner_von(fall)
    assert von == {"a.txt": baum["papierkorb"]["id"], "b.txt": baum["papierkorb"]["id"],
                   "c.txt": baum["eingang"]["id"]}
    assert _baum(fall)["papierkorb"]["anzahl"] == 2
    # Wiederherstellen = zurück in den Eingang; Dateien bleiben unverändert auf der Platte
    fall.post("/api/mandates/tf/dokumente/verschieben", json={"namen": ["a.txt"], "ordner": baum["eingang"]["id"]})
    assert _ordner_von(fall)["a.txt"] == baum["eingang"]["id"]
    assert fall.get("/api/mandates/tf/dokumente/b.txt").content == b"b.txt"
    # Unbekannte Datei oder Ordner → 404, nichts wird geändert
    for namen, ordner in ((["a.txt", "fehlt.txt"], baum["papierkorb"]["id"]), (["a.txt"], 999999),
                          (["../tf/eingang/a.txt"], baum["papierkorb"]["id"])):
        r = fall.post("/api/mandates/tf/dokumente/verschieben", json={"namen": namen, "ordner": ordner})
        assert r.status_code == 404
    assert _ordner_von(fall)["a.txt"] == baum["eingang"]["id"]
    assert fall.post("/api/mandates/tf/dokumente/verschieben",
                     json={"namen": [], "ordner": baum["eingang"]["id"]}).status_code == 422


def test_upload_in_ordner_auch_anhaenge(fall):
    baum = _baum(fall)
    sv = baum["schriftverkehr"]["id"]
    _hoch(fall, "brief.txt", sv)
    # Ungültig, fremd oder Papierkorb → Eingang
    _hoch(fall, "x.txt", "abc", inhalt=b"x")
    _hoch(fall, "y.txt", baum["papierkorb"]["id"], inhalt=b"y")
    _hoch(fall, "z.txt", 999999, inhalt=b"z")
    mail = (b"From: a@example.com\r\nTo: b@example.com\r\nSubject: Test\r\nMIME-Version: 1.0\r\n"
            b"Content-Type: multipart/mixed; boundary=X\r\n\r\n--X\r\nContent-Type: text/plain\r\n\r\n"
            b"Hallo\r\n--X\r\nContent-Type: text/plain\r\nContent-Disposition: attachment; "
            b"filename=anhang.txt\r\n\r\nErfundener Anhang\r\n--X--\r\n")
    r = fall.post("/api/mandates/tf/documents", files={"file": ("post.eml", mail, "message/rfc822")},
                  data={"ordner": str(sv)})
    assert r.status_code == 200, r.text
    von = _ordner_von(fall)
    assert von["brief.txt"] == von["post.eml"] == von["anhang.txt"] == sv
    assert von["x.txt"] == von["y.txt"] == von["z.txt"] == baum["eingang"]["id"]


def test_fremder_fall_und_fremde_ordner_id(fall):
    _fall(fall, "anderer")
    fremd = _neu(fall, "Fremd", slug="anderer").json()["id"]
    fremd_eingang = _baum(fall, "anderer")["eingang"]["id"]
    _hoch(fall, "a.txt")
    _hoch(fall, "b.txt", slug="anderer")
    for oid in (fremd, fremd_eingang):
        assert fall.post("/api/mandates/tf/dokumente/verschieben",
                         json={"namen": ["a.txt"], "ordner": oid}).status_code == 404
        assert fall.patch(f"/api/mandates/tf/ordner/{oid}", json={"name": "x"}).status_code == 404
        assert fall.delete(f"/api/mandates/tf/ordner/{oid}").status_code == 404
        assert _neu(fall, "x", oid).status_code == 404
    # Datei eines anderen Falls
    assert fall.post("/api/mandates/tf/dokumente/verschieben",
                     json={"namen": ["b.txt"], "ordner": _baum(fall)["papierkorb"]["id"]}).status_code == 404
    # Upload mit fremder Ordner-ID landet im eigenen Eingang
    _hoch(fall, "c.txt", fremd, inhalt=b"c")
    assert _ordner_von(fall)["c.txt"] == _baum(fall)["eingang"]["id"]
    assert "Fremd" in _baum(fall, "anderer")
    for weg in ("/api/mandates/..%2Ftf/ordner", "/api/mandates/gibtsnicht/ordner"):
        assert fall.get(weg).status_code == 404
    assert _neu(fall, "x", slug="gibtsnicht").status_code == 404


def test_rechte(test_env):
    from fastapi.testclient import TestClient
    from feeagent import auth, db, server
    test_env.post("/api/login", json={"username": "kanzleichef", "password": "test"})
    _fall(test_env)
    eingang = _baum(test_env)["eingang"]["id"]
    # Nicht angemeldet
    anonym = TestClient(server.app, client=("10.0.0.51", 5))
    assert anonym.get("/api/mandates/tf/ordner").status_code == 401
    assert anonym.post("/api/mandates/tf/ordner", json={"name": "x"}).status_code == 401
    # Mit Startpasswort darf niemand schreiben
    start = auth.register("neu", "nutzer")
    neu = TestClient(server.app, client=("10.0.0.51", 5))
    neu.post("/api/login", json={"username": "neu", "password": start})
    assert neu.post("/api/mandates/tf/ordner", json={"name": "x"}).status_code == 403
    assert neu.post("/api/mandates/tf/dokumente/verschieben",
                    json={"namen": ["a.txt"], "ordner": eingang}).status_code == 403
    # Nutzer dürfen wie beim Hochladen auch Ordner ändern
    konto("anna")
    anna = TestClient(server.app, client=("10.0.0.51", 5))
    anna.post("/api/login", json={"username": "anna", "password": "test"})
    assert _neu(anna, "Von Anna").status_code == 200
    assert db.audit_liste("tf")[0]["user"] == "anna"


def test_fall_loeschen_entfernt_ordner(fall):
    from feeagent import db
    _neu(fall, "GEHEIM-ordner")
    _hoch(fall, "a.txt", _baum(fall)["GEHEIM-ordner"]["id"])
    assert fall.delete("/api/mandates/tf?trotzdem=true").status_code == 200
    # Archiviert: Zuordnung bleibt erhalten und kommt beim Wiederherstellen zurück
    name = fall.get("/api/archiv").json()[0]["name"]
    assert fall.post(f"/api/archiv/{name}/wiederherstellen").status_code == 200
    assert _baum(fall)["GEHEIM-ordner"]["anzahl"] == 1
    fall.delete("/api/mandates/tf?trotzdem=true")
    name = fall.get("/api/archiv").json()[0]["name"]
    r = fall.request("DELETE", f"/api/archiv/{name}", json={"bestaetigung": "tf", "grund": "test"})
    assert r.status_code == 200, r.text
    with sqlite3.connect(db.DB_PATH) as c:
        assert c.execute("SELECT COUNT(*) FROM ordner").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM datei_ordner").fetchone()[0] == 0
    # Neuer Fall mit gleichem Namen erbt nichts
    _fall(fall)
    assert "GEHEIM-ordner" not in _baum(fall)


def test_aeltere_version_loescht_fall(fall):
    """Löscht eine Version ohne Ordnertabellen den Fall, räumt der Auslöser auf."""
    from feeagent import db
    _neu(fall, "Alt")
    with sqlite3.connect(db.DB_PATH) as c:
        c.execute("DELETE FROM mandate_meta WHERE mandate='tf'")
        assert c.execute("SELECT COUNT(*) FROM ordner WHERE mandate='tf'").fetchone()[0] == 0


def test_export_enthaelt_zuordnung(fall):
    _neu(fall, "Akten")
    _hoch(fall, "a.txt", _baum(fall)["Akten"]["id"])
    daten = fall.get("/api/export").json()["daten"]
    assert any(o["name"] == "Akten" for o in daten["ordner"])
    assert daten["datei_ordner"] == [{"mandate": "tf", "datei": "a.txt", "ordner": _baum(fall)["Akten"]["id"]}]


def test_ordner_waehrend_upload_geloescht(fall, monkeypatch):
    """Texterkennung läuft ohne Sperre: Wird der Zielordner inzwischen gelöscht, kommt die Datei in den Eingang."""
    from feeagent import ocr
    gid = _neu(fall, "Gutachten").json()["id"]
    echt = ocr.process_document

    def langsam(src, ordner):
        assert fall.delete(f"/api/mandates/tf/ordner/{gid}").status_code == 200
        return echt(src, ordner)
    monkeypatch.setattr(ocr, "process_document", langsam)
    _hoch(fall, "scan.txt", gid)
    assert _ordner_von(fall) == {"scan.txt": _baum(fall)["eingang"]["id"]}


def test_identische_datei_erneut_hochladen_verschiebt_nicht(fall):
    baum = _baum(fall)
    _hoch(fall, "a.txt", baum["gericht"]["id"] if "gericht" in baum else baum["schriftverkehr"]["id"])
    vorher = _ordner_von(fall)["a.txt"]
    _hoch(fall, "a.txt", baum["eingang"]["id"])
    assert _ordner_von(fall) == {"a.txt": vorher}


@pytest.mark.parametrize("pfad", ["/api/mandates/tf/ordner/99999999999999999999"])
def test_riesige_ordner_id(fall, pfad):
    assert fall.patch(pfad, json={"name": "x"}).status_code == 422
    assert fall.delete(pfad).status_code == 422
    r = fall.post("/api/mandates/tf/dokumente/verschieben", json={"namen": ["a.txt"], "ordner": 10**20})
    assert r.status_code == 422


def test_altdaten_entfernen_raeumt_ordner(fall):
    from feeagent import db
    _neu(fall, "Alt")
    db.altdaten_entfernen("tf")
    assert "Alt" not in _baum(fall)
