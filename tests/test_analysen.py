"""KI-Analysen im Hintergrund: Fortschritt, Speicherung, Abbruch, Fundstellenprüfung."""
import threading
import time

import pytest

URL = "/api/mandates/tf/analysen"


def _fall(client):
    assert client.post("/api/mandates", json={"slug": "tf", "anzeigename": "T"}).status_code == 200


def _warte(client, aid, *status):
    for _ in range(200):
        a = client.get(f"{URL}/{aid}").json()
        if a["status"] in status:
            return a
        time.sleep(0.02)
    raise AssertionError(a)


@pytest.fixture()
def bremse(monkeypatch):
    """KI, die vor jeder Antwort auf die Freigabe wartet."""
    import feeagent.agent as agent
    frei = threading.Semaphore(0)

    def llm(*a, **k):
        assert frei.acquire(timeout=10)
        return "Antwort"
    monkeypatch.setattr(agent, "llm_chat", llm)
    yield frei
    for _ in range(20):
        frei.release()


def test_fortschritt_und_gespeichertes_ergebnis(client, bremse):
    import feeagent.agent as agent
    _fall(client)
    r = client.post(URL, json={"frage": "Was gilt?"})
    assert r.status_code == 202
    aid = r.json()["id"]
    assert _warte(client, aid, "laeuft")["phasen"] == []
    bremse.release()
    for _ in range(200):
        phasen = client.get(f"{URL}/{aid}").json()["phasen"]
        if phasen:
            break
        time.sleep(0.02)
    assert [p["name"] for p in phasen] == ["analyse"]
    # Je Fall nur eine Analyse; währenddessen nicht archivieren
    assert client.post(URL, json={"frage": "Zweite"}).status_code == 409
    assert client.delete("/api/mandates/tf?trotzdem=true").status_code == 409
    for _ in range(4):
        bremse.release()
    a = _warte(client, aid, "fertig")
    assert len(a["phasen"]) == 5 and agent.DISCLAIMER in a["ergebnis"]
    liste = client.get(URL).json()
    assert [(x["id"], x["frage"], x["status"]) for x in liste] == [(aid, "Was gilt?", "fertig")]
    assert client.delete("/api/mandates/tf").status_code == 200


def test_abbrechen_schreibt_nichts_mehr(client, bremse, monkeypatch):
    import feeagent.memory as memory
    notiert = []
    monkeypatch.setattr(memory, "distill", lambda *a, **k: notiert.append(a))
    _fall(client)
    aid = client.post(URL, json={"frage": "x"}).json()["id"]
    _warte(client, aid, "laeuft")
    assert client.post(f"{URL}/{aid}/abbrechen").status_code == 200
    bremse.release()  # die laufende Antwort kommt erst nach dem Abbruch
    time.sleep(0.2)
    a = client.get(f"{URL}/{aid}").json()
    assert (a["status"], a["phasen"], notiert) == ("abgebrochen", [], [])
    assert client.post(f"{URL}/{aid}/abbrechen").status_code == 409


def test_fehler_wird_gespeichert(client, monkeypatch):
    import feeagent.agent as agent

    def kaputt(*a, **k):
        raise OSError("§ 1 nicht erreichbar")
    monkeypatch.setattr(agent, "llm_chat", kaputt)
    _fall(client)
    a = _warte(client, client.post(URL, json={"frage": "x"}).json()["id"], "fehler")
    assert "nicht erreichbar" in a["fehler"] and a["ergebnis"] == ""
    assert client.get("/api/mandates/tf/memory").json() == []


def test_neustart_markiert_laufende_als_abgebrochen(client):
    import feeagent.db as db
    _fall(client)
    aid, _ = db.analyse_neu("tf", "kanzleichef", "x")
    db.analysen_nach_neustart()
    assert client.get(f"{URL}/{aid}").json()["status"] == "abgebrochen"


def test_analyse_nur_im_eigenen_fall(client):
    import feeagent.db as db
    _fall(client)
    client.post("/api/mandates", json={"slug": "b", "anzeigename": "B"})
    aid, _ = db.analyse_neu("tf", "kanzleichef", "geheim")
    assert client.get(f"/api/mandates/b/analysen/{aid}").status_code == 404
    assert client.post(f"/api/mandates/b/analysen/{aid}/abbrechen").status_code == 409
    assert client.get("/api/mandates/b/analysen").json() == []
    assert client.post(URL, json={"frage": "  "}).status_code == 400


@pytest.mark.parametrize("antworten,nachgebessert,warnung", [
    (["§ 1 BGB gilt", "§ 1 BGB ⚠️ UNVERIFIZIERT"], True, False),
    (["§ 1 BGB gilt", "§ 1 BGB gilt"], True, True),
    (["Keine Fundstelle"], False, False),
])
def test_fundstellen_einmal_nachbessern(monkeypatch, antworten, nachgebessert, warnung):
    import feeagent.agent as agent
    monkeypatch.setattr(agent, "PHASES", [("recherche", "Recherchiere")])
    prompts = []

    def llm(endpoint, model, system, user, *a, **k):
        prompts.append(user)
        return antworten[len(prompts) - 1]
    monkeypatch.setattr(agent, "llm_chat", llm)
    r = agent.run_workflow("x", "", {"endpoint": "", "model": ""}, darf_senden=lambda: True)
    assert len(prompts) == (2 if nachgebessert else 1)
    assert r["phases"][0]["output"].startswith(agent.WARNUNG) is warnung
    # Auch ein Haftungshinweis mit Paragraf gilt nicht als Fundstelle
    assert not agent.fundstellen_offen(agent.DISCLAIMER)


def test_jede_tabelle_mit_falldaten_wird_geloescht(client):
    """Neue Tabellen mit Spalte 'mandate' müssen in FALL_TABELLEN stehen."""
    import feeagent.db as db
    with db.conn() as c:
        tabellen = {t for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'")
                    if "mandate" in [r[1] for r in c.execute(f"PRAGMA table_info({t})")]}
    assert tabellen - {"audit"} == set(db.FALL_TABELLEN)


def test_schema_nur_einmal_je_datenbank(client, monkeypatch):
    from feeagent import schema
    aufrufe = []
    monkeypatch.setattr(schema, "anlegen", lambda c: aufrufe.append(1))
    client.get("/api/mandates")
    assert aufrufe == []


def test_seiten_ohne_inline_code(client):
    """Strenge CSP: keine eingebetteten Skripte oder Stile, auch nicht im Portal."""
    csp = client.get("/").headers["content-security-policy"]
    assert "unsafe-inline" not in csp and "script-src 'self'" in csp
    _fall(client)
    seiten = [client.get("/").text, client.get("/anfrage").text,
              client.get(client.post("/api/mandates/tf/portal").json()["url"]).text,
              client.get("/portal/ungueltig").text]
    for s in seiten:
        assert "<style" not in s and " style=" not in s and " on" + "load=" not in s
        assert "<script>" not in s
    from fastapi.testclient import TestClient
    from feeagent import server
    gast = TestClient(server.app, client=("10.0.0.54", 1))
    assert gast.get("/anfrage").status_code == 200
    assert gast.get("/static/app.css").status_code == 200
    assert gast.get("/static/..%2f..%2ffeeagent%2fdb.py").status_code == 404
    assert gast.get("/staticx").status_code == 401
