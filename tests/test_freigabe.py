"""Cloud-KI nur mit Freigabe je Fall, getrennte Ziele, letzter Admin."""
import re
import sqlite3
import threading
import zipfile
from pathlib import Path

import pytest
from conftest import KI
from fastapi.testclient import TestClient

JS = Path(__file__).resolve().parent.parent / "web" / "static" / "js"
A, B = "https://a.example/v1", "https://b.example/v1"
CLOUD = {**KI, "endpoint": "http://localhost:1234/v1", "model": "lokal-m", "api_key": "LOKAL-KEY",
         "cloud_endpoint": A, "cloud_model": "cloud-m", "cloud_api_key": "CLOUD-KEY"}
FREIGABE = {"endpoint": A, "modell": "cloud-m", "bestaetigt": True,
            "nachweis": "Vermerk vom 01.02.2027"}
# freigabe_id 1: erste Freigabe in der leeren Test-Datenbank
START = {"frage": "x", "ziel": "cloud", "extern_ok": True, "freigabe_id": 1}
WEG = "/api/mandates/tf/ki-freigabe"
ANALYSEN = "/api/mandates/tf/analysen"


def _fall(client, slug="tf"):
    assert client.post("/api/mandates", json={"slug": slug, "anzeigename": "T"}).status_code == 200


def _speichern(client, **felder):
    r = client.post("/api/settings", json={**CLOUD, **felder})
    assert r.status_code == 200, r.text
    return r.json()["widerrufen"]


def _fertig():
    for t in threading.enumerate():
        if "(_lauf)" in t.name:
            t.join(10)
            assert not t.is_alive()


def _roh(slug="tf"):
    import feeagent.db as db
    return [(f["id"], f["grund"]) for f in reversed(db.ki_freigaben(slug))]


@pytest.fixture()
def anna(client):
    from conftest import konto
    from feeagent import server
    konto("anna")
    c = TestClient(server.app, client=("10.0.0.91", 5))
    assert c.post("/api/login", json={"username": "anna", "password": "test"}).status_code == 200
    return c


@pytest.fixture()
def gesendet(monkeypatch):
    """Jeder Modellaufruf als (Endpoint, Modell, Key); aktion läuft während des Aufrufs."""
    import feeagent.agent as agent

    class Gesendet(list):
        antwort = "Antwort"

        def aktion(self):
            pass
    liste = Gesendet()

    def llm(endpoint, model, system, user, api_key="", timeout=600):
        liste.append((endpoint, model, api_key))
        liste.aktion()
        return liste.antwort
    monkeypatch.setattr(agent, "llm_chat", llm)
    return liste


@pytest.fixture()
def frei(client):
    """Fall mit eingerichteten Zielen und gültiger Freigabe."""
    _fall(client)
    _speichern(client)
    r = client.post(WEG, json=FREIGABE)
    assert r.status_code == 200, r.text
    return r.json()["id"]


# ---------------------------------------------------------------- Letzter Admin

@pytest.mark.parametrize("aktion", ["remove", "set_role"])
def test_letzter_admin_auch_bei_gleichzeitigen_aenderungen(client, monkeypatch, aktion):
    import feeagent.auth as auth
    import feeagent.db as db
    auth.register("zwei", "admin")
    ergebnis, start = [], threading.Barrier(2)

    def lauf(name):
        start.wait(5)
        try:
            ergebnis.append(auth.remove(name) if aktion == "remove"
                            else auth.set_role(name, "nutzer"))
        except auth.LetzterAdmin:
            ergebnis.append("letzter")
    echt, beide = db._letzter_admin, threading.Barrier(2)

    def pruefung(c, name):
        letzter = echt(c, name)
        try:
            beide.wait(0.5)  # ohne Transaktion sähen hier beide noch zwei Admins
        except threading.BrokenBarrierError:
            pass
        return letzter
    monkeypatch.setattr(db, "_letzter_admin", pruefung)
    faeden = [threading.Thread(target=lauf, args=(n,)) for n in ("kanzleichef", "zwei")]
    for f in faeden:
        f.start()
    for f in faeden:
        f.join(10)
    assert sorted(map(str, ergebnis)) == ["True", "letzter"]
    assert [u["role"] for u in db.load_users().values()].count("admin") == 1


def test_meldungen_fuer_letzten_admin_bleiben(client):
    for weg, text in (("role", "herabgestuft"), ("remove", "entfernt")):
        r = client.post(f"/api/users/{weg}", json={"username": "kanzleichef", "role": "nutzer"})
        assert r.status_code == 400
        assert r.json()["detail"] == f"Der letzte Admin kann nicht {text} werden"
        r = client.post(f"/api/users/{weg}", json={"username": "niemand", "role": "nutzer"})
        assert r.status_code == 404


# ---------------------------------------------------------------- Zwei Ziele

@pytest.mark.parametrize("alt,lokal,cloud", [
    ({"endpoint": A, "model": "m", "api_key": "K"}, ("", "", ""), (A, "m", "K")),
    ({"endpoint": "http://8.8.8.8/v1", "model": "m", "api_key": "K"},
     ("", "", ""), ("http://8.8.8.8/v1", "m", "K")),
    ({"endpoint": "http://10.0.0.5/v1", "model": "m", "api_key": "K"},
     ("http://10.0.0.5/v1", "m", "K"), ("", "", "")),
    # Ollama leitet dieses Modell an die Cloud weiter
    ({"endpoint": "http://localhost:11434/v1", "model": "glm-4.7:cloud", "api_key": ""},
     ("", "", ""), ("http://localhost:11434/v1", "glm-4.7:cloud", "")),
    ({"endpoint": "", "model": "m", "api_key": "K"}, ("", "", ""), ("", "", "")),
    ({}, ("http://localhost:8080/v1", "local-model", ""), ("", "", "")),
])
def test_alte_einstellungen_ohne_schreibzugriff(client, alt, lokal, cloud):
    import feeagent.db as db
    db.set_settings(alt)
    vorher = db.get_settings({})
    s = client.get("/api/settings").json()
    assert (s["endpoint"], s["model"], s["api_key"]) == lokal
    assert (s["cloud_endpoint"], s["cloud_model"], s["cloud_api_key"]) == cloud
    _fall(client)
    client.get(WEG)
    assert db.get_settings({}) == vorher


def test_erstes_speichern_schreibt_alle_felder(client):
    import feeagent.db as db
    db.set_settings({"endpoint": A, "model": "m", "api_key": "K"})
    s = client.get("/api/settings").json()
    # Alter offener Tab: kennt die neuen Felder nicht und überschreibt nichts
    alt = {"endpoint": "http://localhost/v1", "model": "x", "api_key": "", "stundensatz": ""}
    assert client.post("/api/settings", json=alt).status_code == 422
    assert db.get_settings({}) == {"endpoint": A, "model": "m", "api_key": "K"}
    assert client.post("/api/settings", json=s).json() == {"ok": True, "widerrufen": 0}
    assert db.get_settings({}) == {
        "endpoint": "", "model": "", "api_key": "", "cloud_endpoint": A, "cloud_model": "m",
        "cloud_api_key": "K", "stundensatz": ""}
    assert client.get("/api/settings").json() == s


def test_speichern_ist_ganz_oder_gar_nicht(client, frei):
    import feeagent.db as db
    vorher = db.get_settings({})
    with db.conn() as c:  # der letzte Schritt (Protokoll) schlägt fehl
        c.execute("CREATE TRIGGER kaputt BEFORE INSERT ON audit "
                  "BEGIN SELECT RAISE(ABORT, 'kaputt'); END")
    with pytest.raises(sqlite3.IntegrityError):
        client.post("/api/settings", json={**CLOUD, "cloud_endpoint": B, "cloud_api_key": "NEU"})
    with pytest.raises(sqlite3.IntegrityError):
        client.request("DELETE", WEG)
    with db.conn() as c:
        c.execute("DROP TRIGGER kaputt")
    assert db.get_settings({}) == vorher and _roh() == [(frei, "")]


@pytest.mark.parametrize("felder", [
    {"endpoint": A}, {"endpoint": "http://8.8.8.8/v1"}, {"endpoint": "http://ollama:11434/v1"},
    {"model": "glm:cloud"}, {"model": "gpt-oss:120b-cloud"}, {"model": " X:CLOUD "},
    {"endpoint": "http://u:p@localhost/v1"}, {"endpoint": "http://localhost/v1?k=1"},
    {"endpoint": "http://localhost/v1#x"}, {"endpoint": "http://localhost:99999/v1"},
    {"cloud_endpoint": "http://a.example/v1"}, {"cloud_endpoint": "https://u:p@a.example/v1"},
    {"cloud_endpoint": A + "?"}, {"cloud_endpoint": A + "#"}, {"cloud_endpoint": A + "?k=1"},
    {"cloud_endpoint": "https://a.example%2f.b.example/v1"},
    {"cloud_endpoint": "https://a.example\\@b.example/v1"},
    {"cloud_endpoint": "https://a.example/v 1"}, {"cloud_endpoint": "https://a.ex\tample/v1"},
    {"cloud_model": ""}, {"cloud_model": "a\nb"},
])
def test_unzulaessige_ziele_werden_abgelehnt(client, gesendet, felder):
    import feeagent.db as db
    eingabe = {**CLOUD, "api_key": "", "cloud_api_key": "", **felder}
    assert client.post("/api/settings", json=eingabe).status_code == 400
    assert db.get_settings({}) == {}
    vor = "cloud_" if next(iter(felder)).startswith("cloud_") else ""
    probe = {"slot": "cloud" if vor else "lokal", "endpoint": eingabe[vor + "endpoint"],
             "model": eingabe[vor + "model"], "api_key": ""}
    if felder != {"cloud_model": ""}:  # beim Testen darf das Modell noch fehlen
        assert client.post("/api/test", json=probe).status_code == 400
        assert client.post("/api/models", json=probe).status_code == 400
    assert gesendet == []


def test_bekanntes_relay_gehoert_in_die_cloud_und_braucht_freigabe(client, gesendet):
    _fall(client)
    _speichern(client, endpoint="", model="", api_key="", cloud_api_key="",
               cloud_endpoint="http://localhost:11434/v1", cloud_model="glm:cloud")
    assert client.post(ANALYSEN, json=START).status_code == 409
    assert client.post(ANALYSEN, json={"frage": "x"}).status_code == 409
    assert gesendet == []


def test_schluessel_bleiben_beim_anbieter(client, gesendet):
    import feeagent.db as db
    _speichern(client)
    vorher = db.get_settings({})
    for key in ("CLOUD-KEY", " CLOUD-KEY ", "LOKAL-KEY"):
        for pfad in ("/api/test", "/api/models"):
            for slot, ziel in (("cloud", B), ("lokal", "http://localhost:9999/v1")):
                r = client.post(pfad, json={"slot": slot, "endpoint": ziel, "model": "m",
                                            "api_key": key})
                assert r.status_code == 400 and "anderen Anbieter" in r.json()["detail"]
    for felder in ({"cloud_endpoint": B}, {"endpoint": "http://localhost:9999/v1"},
                   {"api_key": "CLOUD-KEY"}, {"cloud_api_key": "LOKAL-KEY"},
                   {"api_key": "GLEICH", "cloud_api_key": "GLEICH"},
                   {"api_key": "CLOUD-KEY", "cloud_api_key": ""}):
        assert client.post("/api/settings", json={**CLOUD, **felder}).status_code == 400, felder
    assert db.get_settings({}) == vorher and gesendet == []
    # Gleicher Anbieter, anderer Pfad: erlaubt
    r = client.post("/api/test", json={"slot": "cloud", "endpoint": "https://a.example:443/v2",
                                       "model": "m", "api_key": "CLOUD-KEY"})
    assert r.json()["ok"] and gesendet == [("https://a.example:443/v2", "m", "CLOUD-KEY")]
    # Ohne Adresse bleibt auch kein Schlüssel zurück
    _speichern(client, cloud_endpoint="")
    s = client.get("/api/settings").json()
    assert (s["cloud_endpoint"], s["cloud_model"], s["cloud_api_key"]) == ("", "", "")


# ---------------------------------------------------------------- Freigabe erteilen

def test_ohne_freigabe_keine_cloud_und_kein_ausweichen(client, gesendet):
    _fall(client)
    _speichern(client, endpoint="", model="", api_key="")
    r = client.post(ANALYSEN, json={"frage": "x"})  # Standard ist lokal
    assert r.status_code == 409 and "kein lokales Modell" in r.json()["detail"]
    r = client.post(ANALYSEN, json=START)
    assert r.status_code == 409 and "Cloud-Freigabe" in r.json()["detail"]
    assert client.post(WEG, json=FREIGABE).status_code == 200
    # Auch mit Freigabe weicht „lokal" nie auf die Cloud aus
    for start in ({"frage": "x"}, {"frage": "x", "extern_ok": True}):
        assert client.post(ANALYSEN, json=start).status_code == 409
    assert client.post(ANALYSEN, json={**START, "extern_ok": False}).status_code == 409
    assert client.post(ANALYSEN, json={**START, "ziel": "egal"}).status_code == 422
    assert gesendet == []
    assert client.post(ANALYSEN, json=START).status_code == 202
    _fertig()
    assert set(gesendet) == {(A, "cloud-m", "CLOUD-KEY")}
    # Ohne Cloud-Ziel nutzt „cloud" auch nicht das lokale Modell
    gesendet.clear()
    _speichern(client, cloud_endpoint="")
    r = client.post(ANALYSEN, json=START)
    assert r.status_code == 409 and "kein Cloud-Modell" in r.json()["detail"] and gesendet == []


def test_jedes_ziel_nutzt_nur_seinen_schluessel(client, frei, gesendet):
    import feeagent.db as db
    assert client.post(ANALYSEN, json={"frage": "x"}).status_code == 202
    _fertig()
    assert set(gesendet) == {("http://localhost:1234/v1", "lokal-m", "LOKAL-KEY")}
    gesendet.clear()
    assert client.post(ANALYSEN, json=START).status_code == 202
    _fertig()
    assert set(gesendet) == {(A, "cloud-m", "CLOUD-KEY")}
    with db.conn() as c:
        assert c.execute("SELECT modell, freigabe_id FROM analysen ORDER BY id").fetchall() == [
            ("lokal-m", None), ("cloud-m", frei)]


def test_freigabe_gilt_nur_fuer_diesen_fall(client, frei, gesendet):
    _fall(client, "b")
    assert client.post("/api/mandates/b/analysen", json=START).status_code == 409
    assert client.get("/api/mandates/b/ki-freigabe").json()["aktiv"] is False
    assert gesendet == []
    assert client.get("/api/mandates/fehlt/ki-freigabe").status_code == 404
    assert client.post("/api/mandates/fehlt/ki-freigabe", json=FREIGABE).status_code == 404


def test_freigabe_pruefungen(client):
    _fall(client)
    assert client.post(WEG, json=FREIGABE).status_code == 409  # kein Cloud-Ziel eingerichtet
    _speichern(client)
    for falsch in ({"endpoint": B}, {"modell": "anderes"}, {"endpoint": A + "/"}):
        r = client.post(WEG, json={**FREIGABE, **falsch})
        assert r.status_code == 409 and "geändert" in r.json()["detail"], falsch
    for falsch in ({"bestaetigt": False}, {"bestaetigt": "true"}, {"nachweis": "kurz"},
                   {"nachweis": " " * 20}, {"nachweis": "x" * 501}):
        assert client.post(WEG, json={**FREIGABE, **falsch}).status_code == 422, falsch
    ohne = {k: v for k, v in FREIGABE.items() if k != "bestaetigt"}
    assert client.post(WEG, json=ohne).status_code == 422
    assert _roh() == []
    assert client.post(WEG, json={**FREIGABE, "nachweis": "x" * 500}).status_code == 200
    assert client.post(WEG, json=FREIGABE).status_code == 409  # höchstens eine aktive
    import feeagent.db as db
    with pytest.raises(sqlite3.IntegrityError), db.conn() as c:
        c.execute("INSERT INTO ki_freigaben(mandate,endpoint,host,modell,text,nachweis,"
                  "erteilt_von,erteilt_am) VALUES('tf','','','','','','','')")


def test_rechte_text_protokoll_und_export(client, anna, frei):
    text = ("Ich bestätige: Die Kanzlei hat für diesen Fall die Übermittlung an a.example "
            "(Modell cloud-m) rechtlich geklärt, insbesondere § 203 StGB, § 43e BRAO, DSGVO und "
            "Anbietervertrag. FEE-Agent speichert nur diese Bestätigung und prüft nicht, ob die "
            "Nutzung zulässig ist.")
    sicht = anna.get(WEG).json()
    assert set(sicht) == {"aktiv", "id", "host", "modell", "text", "ziele"}
    assert (sicht["aktiv"], sicht["host"], sicht["modell"], sicht["text"]) == (
        True, "a.example", "cloud-m", text)
    assert "Vermerk" not in str(sicht) and "KEY" not in str(sicht)
    assert anna.post(WEG, json=FREIGABE).status_code == 403
    assert anna.request("DELETE", WEG).status_code == 403
    admin = client.get(WEG).json()
    assert admin["entwurf"] == text and admin["id"] == frei
    assert admin["verlauf"][0]["nachweis"] == "Vermerk vom 01.02.2027"
    assert admin["verlauf"][0]["text"] == text and "KEY" not in str(admin)
    assert client.request("DELETE", WEG).status_code == 200
    assert client.request("DELETE", WEG).status_code == 409
    assert anna.get(WEG).json()["text"] == ""
    log = [a for a in client.get("/api/audit?mandate=tf").json()
           if a["aktion"].startswith("ki-freigabe")]
    assert [a["aktion"] for a in reversed(log)] == ["ki-freigabe-erteilt", "ki-freigabe-widerrufen"]
    assert all(a["detail"].startswith(f"#{frei}: a.example, cloud-m") for a in log)
    assert "Vermerk" not in str(log)
    export = client.get("/api/export")
    assert "KEY" not in export.text
    assert [f["id"] for f in export.json()["daten"]["ki_freigaben"]] == [frei]
    for weg in ("/api/settings", "/api/export"):
        assert "KEY" not in anna.get(weg).text


# ---------------------------------------------------------------- Start und laufende Analysen

def test_bestaetigung_gilt_nur_fuer_die_gezeigte_freigabe(client, frei, gesendet):
    """Admin wechselt Ziel und Freigabe, während die Rückfrage noch offen ist."""
    _speichern(client, cloud_endpoint=B, cloud_api_key="NEU")
    r = client.post(WEG, json={**FREIGABE, "endpoint": B})
    neu = r.json()["id"]
    assert neu != frei
    for fid in (frei, None):
        r = client.post(ANALYSEN, json={**START, "freigabe_id": fid})
        assert r.status_code == 409 and "nichts gesendet" in r.json()["detail"]
    assert gesendet == [] and client.get(ANALYSEN).json() == []
    assert client.post(ANALYSEN, json={**START, "freigabe_id": neu}).status_code == 202
    _fertig()
    assert {g[0] for g in gesendet} == {B}


def test_start_und_widerruf_gleichzeitig(client, frei, monkeypatch):
    """Der Widerruf wartet auf den Start und bricht die neue Analyse dann ab."""
    import feeagent.db as db
    from feeagent import freigabe
    echt, waehrend, faeden = freigabe.fehler, [], []

    def fehler(ziel):  # läuft in der Transaktion, vor der Prüfung der Freigabe
        if not faeden:
            faeden.append(threading.Thread(
                target=lambda: waehrend.append(db.ki_widerrufen("tf", "kanzleichef", "Test"))))
            faeden[0].start()
            faeden[0].join(0.5)
            assert waehrend == []
        return echt(ziel)
    monkeypatch.setattr(freigabe, "fehler", fehler)
    aid, ziel = db.analyse_neu("tf", "kanzleichef", "x", "cloud", frei)
    faeden[0].join(10)
    assert waehrend == [1]
    assert db.analyse(aid, "tf")["status"] == "abgebrochen"
    assert db.analyse_darf_senden(aid, ziel) is False
    with pytest.raises(freigabe.Gesperrt):
        db.analyse_neu("tf", "kanzleichef", "x", "cloud", frei)


def test_widerruf_in_der_warteschlange(client, frei, gesendet):
    from feeagent import analysen
    with analysen._nacheinander:
        aid = client.post(ANALYSEN, json=START).json()["id"]
        assert client.request("DELETE", WEG).status_code == 200
    _fertig()
    a = client.get(f"{ANALYSEN}/{aid}").json()
    assert (a["status"], a["fehler"], gesendet) == ("abgebrochen", "Cloud-Freigabe widerrufen", [])


def test_widerruf_waehrend_aufruf_verwirft_die_antwort(client, frei, gesendet):
    gesendet.antwort = "Frist: 01.02.2027 läuft ab"
    # Über die Schnittstelle: hinge, falls beim Modellaufruf eine Sperre gehalten würde
    gesendet.aktion = lambda: client.request("DELETE", WEG)
    aid = client.post(ANALYSEN, json=START).json()["id"]
    _fertig()
    a = client.get(f"{ANALYSEN}/{aid}").json()
    assert (a["status"], a["phasen"], a["ergebnis"], len(gesendet)) == ("abgebrochen", [], "", 1)
    assert client.get("/api/mandates/tf/memory").json() == []


def test_widerruf_zwischen_den_phasen(client, frei, gesendet, monkeypatch):
    import feeagent.db as db
    import feeagent.memory as memory
    # distill läuft, nachdem die Phase gespeichert ist und bevor die nächste sendet
    monkeypatch.setattr(memory, "distill", lambda *a: db.ki_widerrufen("tf", "kanzleichef", "Test"))
    aid = client.post(ANALYSEN, json=START).json()["id"]
    _fertig()
    a = client.get(f"{ANALYSEN}/{aid}").json()
    assert (a["status"], len(a["phasen"]), len(gesendet)) == ("abgebrochen", 1, 1)


def test_widerruf_vor_dem_nachbessern(client, frei, gesendet, monkeypatch):
    import feeagent.agent as agent
    monkeypatch.setattr(agent, "PHASES", [("recherche", "Recherchiere")])
    gesendet.antwort = "§ 1 BGB gilt"
    gesendet.aktion = lambda: client.request("DELETE", WEG)
    client.post(ANALYSEN, json=START)
    _fertig()
    assert len(gesendet) == 1


def test_neue_freigabe_belebt_keinen_alten_lauf(client, frei, gesendet):
    import feeagent.db as db
    from feeagent import freigabe

    def neu_freigeben():
        assert client.request("DELETE", WEG).status_code == 200
        assert client.post(WEG, json=FREIGABE).status_code == 200
    gesendet.aktion = neu_freigeben
    aid = client.post(ANALYSEN, json=START).json()["id"]
    _fertig()
    assert len(gesendet) == 1
    assert client.get(f"{ANALYSEN}/{aid}").json()["status"] == "abgebrochen"
    # Selbst wenn die Analyse noch aktiv wäre, zählt nur die Freigabe vom Start
    aid, ziel = db.analyse_neu("tf", "kanzleichef", "x", "cloud", db.ki_freigaben("tf")[0]["id"])
    assert db.analyse_darf_senden(aid, ziel) is True
    with db.conn() as c:
        c.execute("UPDATE ki_freigaben SET widerrufen_am='x' WHERE widerrufen_am=''")
    with pytest.raises(freigabe.Gesperrt):
        db.analyse_darf_senden(aid, ziel)
    assert client.post(WEG, json=FREIGABE).status_code == 200
    with pytest.raises(freigabe.Gesperrt, match="vom Start"):
        db.analyse_darf_senden(aid, ziel)
    with db.conn() as c:  # ohne Freigabe-ID gilt die Analyse nie als freigegeben
        c.execute("UPDATE analysen SET freigabe_id=NULL WHERE id=?", (aid,))
    with pytest.raises(freigabe.Gesperrt):
        db.analyse_darf_senden(aid, ziel)


@pytest.mark.parametrize("start,felder,status,widerrufen", [
    (START, {"cloud_endpoint": B, "cloud_api_key": "NEU"}, "abgebrochen", 1),
    (START, {"cloud_model": "anderes"}, "abgebrochen", 1),
    (START, {"cloud_endpoint": ""}, "abgebrochen", 1),
    (START, {"cloud_api_key": "NEU"}, "fehler", 0),  # neuer Key: Lauf endet, Freigabe bleibt
    (START, {"model": "anderes"}, "fertig", 0),  # das andere Ziel stört nicht
    ({"frage": "x"}, {"model": "anderes"}, "fehler", 0),
    ({"frage": "x"}, {"endpoint": ""}, "fehler", 0),
    ({"frage": "x"}, {"api_key": ""}, "fehler", 0),
    ({"frage": "x"}, {"cloud_model": "anderes"}, "fertig", 1),
])
def test_geaenderte_einstellungen_waehrend_des_laufs(client, frei, gesendet, start, felder,
                                                     status, widerrufen):
    erstes = []

    def aendern():
        if not erstes:
            erstes.append(_speichern(client, **felder))
    gesendet.aktion = aendern
    aid = client.post(ANALYSEN, json=start).json()["id"]
    _fertig()
    a = client.get(f"{ANALYSEN}/{aid}").json()
    assert (a["status"], erstes) == (status, [widerrufen])
    assert len(gesendet) == (5 if status == "fertig" else 1) and len(set(gesendet)) == 1
    assert status != "fehler" or "inzwischen geändert" in a["fehler"]
    assert client.get(WEG).json()["aktiv"] is not bool(widerrufen)


def test_lokales_ziel_wird_vor_jedem_senden_neu_bewertet(client, frei, gesendet, monkeypatch):
    monkeypatch.setenv("FEE_LOKALE_HOSTS", "modell.lan")
    _speichern(client, endpoint="http://modell.lan/v1", api_key="")
    gesendet.aktion = lambda: monkeypatch.delenv("FEE_LOKALE_HOSTS", raising=False)
    aid = client.post(ANALYSEN, json={"frage": "x"}).json()["id"]
    _fertig()
    a = client.get(f"{ANALYSEN}/{aid}").json()
    assert a["status"] == "fehler" and "nicht lokal" in a["fehler"] and len(gesendet) == 1
    assert client.post(ANALYSEN, json={"frage": "x"}).status_code == 409


@pytest.mark.parametrize("start", [START, {"frage": "x"}])
def test_datenbankfehler_verhindert_senden(client, frei, gesendet, monkeypatch, start):
    import feeagent.db as db
    from feeagent import analysen

    def kaputt(*a):
        raise sqlite3.OperationalError("database is locked")
    with analysen._nacheinander:  # Start noch normal, die Prüfung vor dem Senden schlägt fehl
        aid = client.post(ANALYSEN, json=start).json()["id"]
        monkeypatch.setattr(db, "_ki_pruefen", kaputt)
    _fertig()
    assert gesendet == []
    assert client.get(f"{ANALYSEN}/{aid}").json()["status"] == "fehler"


def test_darf_senden_ist_pflicht():
    import feeagent.agent as agent
    with pytest.raises(TypeError, match="darf_senden"):
        agent.run_workflow("x", "", {"endpoint": "", "model": ""})


# ---------------------------------------------------------------- Einstellungen und Lebenslauf

def test_a_b_a_belebt_keine_freigabe(client, frei, gesendet):
    import feeagent.db as db
    _fall(client, "b")
    client.post("/api/mandates/b/ki-freigabe", json=FREIGABE)
    assert _speichern(client) == 0  # nichts geändert
    assert _speichern(client, cloud_api_key="NEU") == 0  # nur der Schlüssel
    assert client.get(WEG).json()["aktiv"] is True
    assert _speichern(client, cloud_endpoint=B, cloud_api_key="B-KEY") == 2
    assert _speichern(client, cloud_api_key="A-KEY") == 0
    assert _roh() == [(frei, "Cloud-Ziel geändert")]
    for slug in ("tf", "b"):
        assert client.get(f"/api/mandates/{slug}/ki-freigabe").json()["aktiv"] is False
        assert client.post(f"/api/mandates/{slug}/analysen", json={
            **START, "freigabe_id": db.ki_freigaben(slug)[0]["id"]}).status_code == 409
        log = client.get(f"/api/audit?mandate={slug}").json()
        assert [a["aktion"] for a in log].count("ki-freigabe-widerrufen") == 1
    assert gesendet == []


def test_aenderung_durch_alte_version_belebt_keine_freigabe(client, gesendet):
    """Vor dem ersten Speichern nutzen beide Versionen dieselbe Adresse."""
    import feeagent.db as db
    db.set_settings({"endpoint": A, "model": "cloud-m", "api_key": "K"})
    _fall(client)
    assert client.post(WEG, json=FREIGABE).status_code == 200
    db.set_settings({"endpoint": B})  # so speichert die alte Version
    assert client.get(WEG).json()["aktiv"] is False
    assert client.post(ANALYSEN, json=START).status_code == 409
    assert _speichern(client) == 1  # zurück zu A
    assert client.post(ANALYSEN, json=START).status_code == 409 and gesendet == []


def test_archivieren_wiederherstellen_loeschen_neu_anlegen(client, frei, gesendet):
    import feeagent.db as db
    name = client.delete("/api/mandates/tf").json()["archiv"].rsplit("/", 1)[1]
    assert _roh() == [(frei, "Fall archiviert")]
    # Eine ältere Version hätte beim Archivieren nicht widerrufen
    with db.conn() as c:
        c.execute("UPDATE ki_freigaben SET widerrufen_am=''")
    assert client.post(f"/api/archiv/{name}/wiederherstellen").status_code == 200
    assert _roh() == [(frei, "Fall wiederhergestellt")]
    assert client.get(WEG).json()["aktiv"] is False
    assert client.post(ANALYSEN, json=START).status_code == 409
    name = client.delete("/api/mandates/tf").json()["archiv"].rsplit("/", 1)[1]
    assert client.request("DELETE", f"/api/archiv/{name}", json={
        "bestaetigung": "tf", "grund": "test"}).status_code == 200
    assert _roh() == []
    # Eine ältere Version hätte diese Zeile beim Löschen stehen lassen
    with db.conn() as c:
        c.execute("INSERT INTO ki_freigaben(mandate,endpoint,host,modell,text,nachweis,"
                  "erteilt_von,erteilt_am) VALUES('tf',?,'a.example','cloud-m','','alt','','')", (A,))
    _fall(client)
    assert _roh() == [] and client.get(WEG).json()["verlauf"] == []
    assert client.post(ANALYSEN, json=START).status_code == 409 and gesendet == []
    # Ein schon vergebener Name entfernt nichts
    fid = client.post(WEG, json=FREIGABE).json()["id"]
    assert client.post("/api/mandates", json={"slug": "tf", "anzeigename": "T"}).status_code == 409
    assert _roh() == [(fid, "")]


def test_fehlgeschlagenes_archivieren_laesst_widerrufen(client, frei, monkeypatch):
    import feeagent.agent as agent

    def kaputt(self, ziel):
        assert _roh() == [(frei, "Fall archiviert")]  # schon vor dem Verschieben
        raise OSError("voll")
    monkeypatch.setattr(Path, "rename", kaputt)
    with pytest.raises(OSError):
        client.delete("/api/mandates/tf")
    assert agent.mandate_path("tf").exists()
    assert client.get(WEG).json()["aktiv"] is False


def test_sicherung_nur_in_der_kopie_widerrufen(client, frei, tmp_path):
    datei = client.post("/api/sicherung").json()["datei"]
    with zipfile.ZipFile(datei) as z:
        (tmp_path / "kopie.db").write_bytes(z.read("feeagent.db"))
        assert not [n for n in z.namelist() if n.endswith(("-wal", "-shm"))]
    with sqlite3.connect(tmp_path / "kopie.db") as c:
        assert c.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        zeile = c.execute("SELECT id, widerrufen_von, grund, widerrufen_am<>'' "
                          "FROM ki_freigaben").fetchall()
    assert zeile == [(frei, "System", "Sicherungskopie", 1)]
    assert _roh() == [(frei, "")] and client.get(WEG).json()["aktiv"] is True


def test_datenbank_ohne_freigaben_wird_erweitert(client, gesendet):
    import feeagent.db as db
    _fall(client)
    assert client.post(ANALYSEN, json={"frage": "alt"}).status_code == 202
    _fertig()
    with db.conn() as c:
        c.execute("DROP TRIGGER fall_geloescht")  # gab es damals auch noch nicht
        c.execute("DROP TABLE ki_freigaben")
        c.execute("ALTER TABLE analysen DROP COLUMN freigabe_id")
        vorher = c.execute("SELECT id, frage, status, ergebnis FROM analysen").fetchall()
    db.set_settings({"endpoint": A, "model": "cloud-m", "api_key": "K"})
    db._bereit.discard(db.DB_PATH)
    gesendet.clear()
    assert client.get(WEG).json()["aktiv"] is False
    assert client.post(ANALYSEN, json=START).status_code == 409 and gesendet == []
    with db.conn() as c:
        assert c.execute("SELECT id, frage, status, ergebnis FROM analysen").fetchall() == vorher
        assert c.execute("SELECT freigabe_id FROM analysen").fetchall() == [(None,)]


# ---------------------------------------------------------------- Oberfläche

def test_oberflaeche_trennt_ziele_und_rechte():
    v = (JS / "seiten/verwaltung.js").read_text(encoding="utf-8")
    bereiche = re.search(r"const KI = \{(.*?)\n\};", v, re.S)[1]
    lokal, cloud = bereiche.split("cloud_: {")
    assert "https://" not in lokal and "http://" not in cloud and "https://" in cloud
    assert "oninput: andereAdresse" in v and "el('api_key').value = ''" in v
    assert "Cloud-Ziel ändern?" in v and "Widerrufene Cloud-Freigaben" in v
    ki = (JS / "seiten/fall/ki.js").read_text(encoding="utf-8")
    assert ki.index("'lokal', `Lokal") < ki.index("['cloud', `Cloud")
    assert "st.aktiv && ['cloud'" in ki and "extern_ok: wolke" in ki
    assert "freigabe_id: wolke ? jetzt.id : null" in ki
    # Direkt vor dem Start wird der Stand neu geladen
    start = ki[ki.index("const start ="):ki.index("await senden(weg(), {")]
    assert "const jetzt = await lesen(url('ki-freigabe'))" in start and "!jetzt.aktiv" in start
    assert "istAdmin() && h('div', { class: 'knoepfe' }" in ki
    assert "istAdmin() && h('details'" in ki
    assert "lassen sich nicht zurückholen" in ki
    for js in JS.rglob("*.js"):  # nichts verlässt sich noch auf das alte Feld
        assert not re.search(r"\.extern\b|\{ extern \}", js.read_text(encoding="utf-8")), js
