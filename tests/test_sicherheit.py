"""Sicherheit: lokale Endpoints, ausgehende Anfragen, Größe, Anmeldung, Abbruch, Einstellungen."""
import asyncio
import http.client
import json
import socket
import threading
import time
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

URL = "/api/mandates/tf/analysen"


def _fall(client):
    assert client.post("/api/mandates", json={"slug": "tf", "anzeigename": "T"}).status_code == 200


def _gast(ip="10.0.0.60"):
    from feeagent import server
    return TestClient(server.app, client=(ip, 5))


# ---------------------------------------------------------------- Lokale Endpoints

@pytest.mark.parametrize("host,extern", [
    ("localhost", False), ("LOCALHOST:1234", False), ("127.0.0.1", False), ("127.9.9.9", False),
    ("10.0.0.5:80", False), ("172.16.0.1", False), ("192.168.1.5", False),
    ("[::1]:8080", False), ("[fd00::5]", False),
    ("134744072", True), ("0x08080808", True), ("010.010.010.010", True), ("127.1", True),
    ("llm", True), ("ollama:11434", True), ("localhost.", True), ("localhost.example", True),
    ("8.8.8.8", True), ("172.32.0.1", True), ("100.64.0.1", True),
    ("0.0.0.0", True), ("[::]", True), ("169.254.169.254", True), ("[fe80::1]", True),
    ("[::ffff:8.8.8.8]", True), ("[::ffff:10.0.0.1]", True), ("[2001::1]", True),
    ("[::1%2eevil.example]", True), ("evil.example@127.0.0.1", True), ("127.0.0.1%2eevil.example", True),
])
def test_nur_eindeutig_lokale_hosts(monkeypatch, host, extern):
    from feeagent import netconfig
    monkeypatch.delenv("FEE_LOKALE_HOSTS", raising=False)
    assert netconfig.endpoint_extern(f"http://{host}/v1") is extern


def test_lokale_hosts_nur_exakt_und_nie_numerisch(monkeypatch):
    from feeagent import netconfig
    monkeypatch.setenv("FEE_LOKALE_HOSTS", " Ollama, 134744072,0x08080808,8.8.8.8,08.8.8.010,"
                                           "::ffff:808:808,,modell.lan")
    for host in ("ollama:11434", "OLLAMA", "modell.lan", "localhost"):
        assert netconfig.endpoint_extern(f"http://{host}/v1") is False, host
    for host in ("llm", "x.ollama", "ollama.example", "134744072", "0x08080808", "8.8.8.8",
                 "08.8.8.010", "[::ffff:808:808]"):
        assert netconfig.endpoint_extern(f"http://{host}/v1") is True, host


# ---------------------------------------------------------------- Ausgehende Anfragen

@pytest.fixture()
def gegenstelle(monkeypatch):
    """Server auf 127.0.0.1, Endpoint oder Proxy: merkt sich (Pfad, Authorization)."""
    for name in ("no_proxy", "NO_PROXY", "http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self.server.anfragen.append((self.path, self.headers.get("Authorization")))
            if self.path.startswith("/um/"):
                self.send_response(self.server.code)
                self.send_header("Location", "/ziel")
                self.end_headers()
                return
            daten = json.dumps({"choices": [{"message": {"content": "ok"}}],
                                "data": [{"id": "modell"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(daten)))
            self.end_headers()
            self.wfile.write(daten)
        do_POST = do_GET

        def log_message(self, *a):
            pass

    s = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    s.anfragen, s.code, s.basis = [], 302, f"http://127.0.0.1:{s.server_port}"
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s
    s.shutdown()
    s.server_close()


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_umleitung_wird_abgelehnt(client, gegenstelle, code):
    import feeagent.agent as agent
    gegenstelle.code = code
    endpoint = gegenstelle.basis + "/um"
    with pytest.raises(urllib.error.HTTPError):
        agent.llm_chat(endpoint, "m", "s", "u", "GEHEIM")
    r = client.post("/api/models", json={"slot": "lokal", "endpoint": endpoint, "model": "",
                                          "api_key": "GEHEIM"})
    assert r.status_code == 502
    assert [p for p, _ in gegenstelle.anfragen] == ["/um/chat/completions", "/um/models"]


def test_proxy_nur_fuer_externe_endpoints(client, gegenstelle, monkeypatch):
    import urllib.request
    import feeagent.agent as agent
    # Die alte Fassung nutzte den gemerkten Opener von urlopen
    monkeypatch.setattr(urllib.request, "_opener", None)
    monkeypatch.setenv("http_proxy", gegenstelle.basis)
    ziel = {"slot": "lokal", "endpoint": gegenstelle.basis + "/v1", "model": "", "api_key": "k"}
    assert agent.llm_chat(ziel["endpoint"], "m", "s", "u", "k") == "ok"
    assert client.post("/api/models", json=ziel).json() == ["modell"]
    # Über einen Proxy stünde hier die ganze Adresse
    assert [p for p, _ in gegenstelle.anfragen] == ["/v1/chat/completions", "/v1/models"]
    gegenstelle.anfragen.clear()
    assert agent.llm_chat("http://extern.invalid/v1", "m", "s", "u", "k") == "ok"
    assert gegenstelle.anfragen == [("http://extern.invalid/v1/chat/completions", "Bearer k")]


# ---------------------------------------------------------------- Größe

def _asgi(pfad, stuecke, *kopf):
    """Direkt an die App, ohne Content-Length: (Status, Header, gelesene Stücke)."""
    from feeagent import server
    gelesen, antwort = [], []

    async def lauf():
        async def receive():
            if len(gelesen) < len(stuecke):
                gelesen.append(1)
                return {"type": "http.request", "body": stuecke[len(gelesen) - 1],
                        "more_body": len(gelesen) < len(stuecke)}
            await asyncio.sleep(3600)

        async def send(nachricht):
            antwort.append(nachricht)

        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                 "method": "POST", "scheme": "http", "path": pfad, "raw_path": pfad.encode(),
                 "root_path": "", "query_string": b"", "client": ("10.0.0.51", 5),
                 "server": ("testserver", 80),
                 "headers": [(b"host", b"testserver"), (b"transfer-encoding", b"chunked"), *kopf]}
        await asyncio.wait_for(server.app(scope, receive, send), 10)

    asyncio.run(lauf())
    return antwort[0]["status"], dict(antwort[0]["headers"]), len(gelesen)


def test_anfrage_ohne_laengenangabe_begrenzt(test_env):
    status, header, gelesen = _asgi("/api/anfrage", [b" " * 16_384] * 20,
                                    (b"content-type", b"application/json"))
    assert (status, gelesen) == (413, 5)  # 4 × 16 KB sind erlaubt, das fünfte Stück nicht
    assert b"frame-ancestors 'none'" in header[b"content-security-policy"]
    assert test_env.post("/api/anfrage", content=b"x" * 65_537).status_code == 413


def test_upload_ohne_laengenangabe_begrenzt(client, monkeypatch):
    from feeagent import schutz
    _fall(client)
    monkeypatch.setattr(schutz, "MAX_UPLOAD", 1000)
    monkeypatch.setattr(schutz, "UPLOAD_RAHMEN", 1000)
    kopf = (b'--x\r\nContent-Disposition: form-data; name="file"; filename="a.txt"\r\n'
            b"Content-Type: text/plain\r\n\r\n")
    status, header, gelesen = _asgi(
        "/api/mandates/tf/documents", [kopf, *[b"a" * 500] * 20, b"\r\n--x--\r\n"],
        (b"content-type", b"multipart/form-data; boundary=x"),
        (b"cookie", b"fee_session=" + client.cookies["fee_session"].encode()))
    assert status == 413 and gelesen <= 5
    assert header[b"x-content-type-options"] == b"nosniff"


def test_chunked_am_echten_server(test_env):
    """413 statt Hänger, und der Server antwortet danach weiter."""
    import uvicorn
    from feeagent import server
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    u = uvicorn.Server(uvicorn.Config(server.app, log_level="error"))
    t = threading.Thread(target=u.run, kwargs={"sockets": [s]}, daemon=True)
    t.start()
    try:
        for _ in range(250):
            if u.started:
                break
            time.sleep(0.02)
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        c.request("POST", "/api/anfrage", body=iter([b" " * 16_384] * 8),
                  headers={"Content-Type": "application/json"}, encode_chunked=True)
        r = c.getresponse()
        assert r.status == 413 and r.getheader("cache-control") == "no-store"
        c.close()
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        c.request("GET", "/anfrage")
        assert c.getresponse().status == 200
        c.close()
    finally:
        u.should_exit = True
        t.join(10)
        s.close()


def test_anfrage_feldlaengen(test_env):
    from conftest import hinweis_freigeben
    voll = {"name": "😀" * 100, "email": "e" * 200, "telefon": "1" * 50, "anliegen": "😀" * 3000,
            "hinweis_id": hinweis_freigeben()}
    for feld in ("name", "email", "telefon", "anliegen"):
        zu_lang = {**voll, feld: voll[feld] + "x"}
        assert test_env.post("/api/anfrage", json=zu_lang).status_code == 422, feld
    assert test_env.post("/api/anfrage", json={**voll, "anliegen": "  "}).status_code == 400
    # Auch mit der längsten JSON-Schreibweise (\\ud83d\\ude00) unter 64 KB
    r = test_env.post("/api/anfrage", content=json.dumps(voll).encode(),
                      headers={"Content-Type": "application/json"})
    assert r.status_code == 200


# ---------------------------------------------------------------- Anmeldung

def test_parallele_anmeldungen_hoechstens_fuenf(test_env, monkeypatch):
    import feeagent.auth as auth
    aufrufe, alle_fuenf = [], threading.Barrier(5)

    def pam(u, p):
        aufrufe.append(u)
        try:
            alle_fuenf.wait(3)  # klappt nur, wenn PAM ohne Sperre läuft
        except threading.BrokenBarrierError:
            pass
        return False
    monkeypatch.setattr(auth, "pam_check", pam)
    faeden = [threading.Thread(target=auth.login, args=("b3n", "falsch", "10.0.0.70"))
              for _ in range(12)]
    for f in faeden:
        f.start()
    for f in faeden:
        f.join(10)
    assert len(aufrufe) == 5 and not alle_fuenf.broken


def test_erfolg_und_abgelaufene_sperre_setzen_zurueck(test_env, monkeypatch):
    import feeagent.auth as auth
    for _ in range(10):
        assert auth.login("b3n", "test", "ip")
    for _ in range(2):
        for _ in range(4):
            assert auth.login("b3n", "falsch", "ip") is None
        assert auth.login("b3n", "test", "ip")  # der fünfte Versuch darf noch gelingen
    for _ in range(5):
        assert auth.login("b3n", "falsch", "ip") is None
    assert auth.login("b3n", "test", "ip") is None
    jetzt = time.time()
    monkeypatch.setattr(auth.time, "time", lambda: jetzt + auth.SPERRE_S + 5)
    assert auth.login("b3n", "falsch", "ip") is None
    assert auth.login("b3n", "test", "ip")


def test_pam_fehler_zaehlt_als_fehlversuch(test_env, monkeypatch):
    import feeagent.auth as auth

    def kaputt(u, p):
        raise OSError("PAM kaputt")
    monkeypatch.setattr(auth, "pam_check", kaputt)
    for _ in range(5):
        with pytest.raises(OSError):
            auth.login("b3n", "test", "ip")
    monkeypatch.setattr(auth, "pam_check", lambda u, p: True)
    assert auth.login("b3n", "test", "ip") is None


def test_entfernen_loescht_sitzungen(client, monkeypatch):
    import feeagent.auth as auth
    monkeypatch.setattr(auth, "pam_check", lambda u, p: True)
    client.post("/api/users", json={"username": "anna", "role": "nutzer"})
    anna = _gast()
    assert anna.post("/api/login", json={"username": "anna", "password": "x"}).status_code == 200
    client.post("/api/users/remove", json={"username": "anna", "role": ""})
    client.post("/api/users", json={"username": "anna", "role": "admin"})
    assert anna.get("/api/me").status_code == 401
    assert client.get("/api/me").status_code == 200


def test_entfernen_waehrend_der_anmeldung(client, monkeypatch):
    import feeagent.auth as auth
    auth.register("anna", "nutzer")
    monkeypatch.setattr(auth, "pam_check", lambda u, p: auth.remove(u))
    assert auth.login("anna", "x", "ip") is None
    assert "anna" not in [s["user"] for s in auth.SESSIONS.values()]


# ---------------------------------------------------------------- Abbruch, Archiv, Löschen

def _fertig():
    """Warten, bis kein Analyse-Thread mehr arbeitet."""
    for t in threading.enumerate():
        if "(_lauf)" in t.name:
            t.join(10)
            assert not t.is_alive()


def test_kein_nachbessern_nach_abbruch(client, monkeypatch):
    import feeagent.agent as agent
    import feeagent.db as db
    _fall(client)
    monkeypatch.setattr(agent, "PHASES", [("recherche", "Recherchiere")])
    gesendet = []

    def llm(endpoint, model, system, user, *a, **k):
        gesendet.append(user)
        db.analyse_abbrechen(db.analysen("tf")[0]["id"], "tf")
        return "§ 1 BGB gilt"
    monkeypatch.setattr(agent, "llm_chat", llm)
    aid = client.post(URL, json={"frage": "x"}).json()["id"]
    _fertig()
    assert len(gesendet) == 1
    assert client.get(f"{URL}/{aid}").json()["status"] == "abgebrochen"


def test_abbruch_vor_dem_ersten_aufruf_sendet_nichts(client, monkeypatch):
    import feeagent.agent as agent
    import feeagent.analysen as analysen
    import feeagent.db as db
    _fall(client)
    gesendet = []
    monkeypatch.setattr(agent, "llm_chat", lambda *a, **k: gesendet.append(a) or "Antwort")

    def kontext(ordner):
        db.analyse_abbrechen(db.analysen("tf")[0]["id"], "tf")
        return "Akte"
    monkeypatch.setattr(analysen, "kontext", kontext)
    assert client.post(URL, json={"frage": "x"}).status_code == 202
    _fertig()
    assert gesendet == []


def test_fehler_in_der_pruefung_sendet_nichts(monkeypatch):
    import feeagent.agent as agent
    gesendet = []
    monkeypatch.setattr(agent, "llm_chat", lambda *a, **k: gesendet.append(a) or "Antwort")

    def kaputt():
        raise OSError("Datenbank gesperrt")
    r = agent.run_workflow("x", "", {"endpoint": "", "model": ""}, darf_senden=kaputt)
    assert gesendet == [] and "Datenbank gesperrt" in r["fehler"] and not r["final"]


def _alles_weg(client, aid, ergebnis):
    """Abbrechen, archivieren und endgültig löschen."""
    ergebnis.append(client.post(f"{URL}/{aid}/abbrechen").status_code)
    archiv = client.delete("/api/mandates/tf?trotzdem=true").json()["archiv"].rsplit("/", 1)[1]
    ergebnis.append(client.request("DELETE", f"/api/archiv/{archiv}", json={
        "bestaetigung": "tf", "grund": "test"}).status_code)


def _keine_falldaten():
    import feeagent.db as db
    with db.conn() as c:
        for t in (*db.FALL_TABELLEN, "audit"):
            assert c.execute(f"SELECT COUNT(*) FROM {t} WHERE mandate='tf'").fetchone()[0] == 0, t


def test_geloescht_waehrend_modellaufruf(client, monkeypatch):
    import feeagent.agent as agent
    _fall(client)
    laeuft, weiter, ergebnis = threading.Event(), threading.Event(), []

    def llm(*a, **k):
        laeuft.set()
        assert weiter.wait(10)
        return "Frist: 01.02.2027 läuft ab"
    monkeypatch.setattr(agent, "llm_chat", llm)
    aid = client.post(URL, json={"frage": "x"}).json()["id"]
    assert laeuft.wait(10)
    _alles_weg(client, aid, ergebnis)  # hängt, falls die Sperre im Modellaufruf gehalten wird
    weiter.set()
    _fertig()
    assert ergebnis == [200, 200]
    _keine_falldaten()


def test_geloescht_zwischen_fortschritt_und_memory(client, monkeypatch):
    """Der Fall darf nicht verschwinden, bevor die Memory-Einträge geschrieben sind."""
    import feeagent.agent as agent
    import feeagent.memory as memory
    _fall(client)
    monkeypatch.setattr(agent, "PHASES", [("analyse", "Analysiere")])
    bereit, ergebnis, faeden = threading.Event(), [], []
    echt = memory.distill

    def llm(*a, **k):
        assert bereit.wait(10)
        return "Frist: 01.02.2027 läuft ab"

    def distill(*a, **k):
        f = threading.Thread(target=_alles_weg, args=(client, aid, ergebnis))
        f.start()
        faeden.append(f)
        f.join(1)  # alte Fassung: hier ist der Fall schon gelöscht
        return echt(*a, **k)
    monkeypatch.setattr(agent, "llm_chat", llm)
    monkeypatch.setattr(memory, "distill", distill)
    aid = client.post(URL, json={"frage": "x"}).json()["id"]
    bereit.set()
    _fertig()
    faeden[0].join(10)
    # Nach der letzten Phase kann die Analyse vor dem Abbruch fertig sein (409)
    assert ergebnis in ([200, 200], [409, 200])
    _keine_falldaten()


def test_start_waehrend_archivierung(client, monkeypatch):
    import feeagent.agent as agent
    import feeagent.db as db
    _fall(client)
    monkeypatch.setattr(agent, "llm_chat", lambda *a, **k: "Antwort")
    echt, codes, faeden = db.fristen, [], []

    def fristen(slug):  # läuft zwischen Prüfung auf aktive Analyse und Umbenennen
        if not faeden:
            faeden.append(threading.Thread(target=lambda: codes.append(
                client.post(URL, json={"frage": "x"}).status_code)))
            faeden[0].start()
            faeden[0].join(0.5)
        return echt(slug)
    monkeypatch.setattr(db, "fristen", fristen)
    assert client.delete("/api/mandates/tf").status_code == 200
    faeden[0].join(10)
    assert codes == [404] and db.analysen("tf") == []


def test_archivierung_waehrend_start(client, monkeypatch):
    import feeagent.agent as agent
    import feeagent.db as db
    _fall(client)
    ende, codes, faeden = threading.Event(), [], []

    def llm(*a, **k):
        assert ende.wait(10)
        return "Antwort"
    monkeypatch.setattr(agent, "llm_chat", llm)
    echt = db.analyse_neu

    def analyse_neu(*a):  # der Ordner ist geprüft, die Analyse noch nicht eingetragen
        faeden.append(threading.Thread(target=lambda: codes.append(
            client.delete("/api/mandates/tf").status_code)))
        faeden[0].start()
        faeden[0].join(0.5)
        return echt(*a)
    monkeypatch.setattr(db, "analyse_neu", analyse_neu)
    r = client.post(URL, json={"frage": "x"})
    faeden[0].join(10)
    ende.set()
    _fertig()
    assert (r.status_code, codes) == (202, [409])
    assert agent.mandate_path("tf").exists()


# ---------------------------------------------------------------- Einstellungen

def test_unbekannte_einstellungen_bleiben_geheim(client, monkeypatch):
    import feeagent.auth as auth
    import feeagent.db as db
    from conftest import KANZLEI
    erwartet = {"endpoint": "http://localhost/v1", "model": "m", "stundensatz": "120,50",
                "api_key": "SCHLUESSEL", "cloud_endpoint": "https://api.example/v1",
                "cloud_model": "c", "cloud_api_key": "CLOUD-SCHLUESSEL"}
    assert client.post("/api/settings", json=erwartet).status_code == 200
    client.put("/api/kanzlei", json=KANZLEI)
    db.set_settings({"smtp_passwort": "STRENG-GEHEIM"})
    monkeypatch.setattr(auth, "pam_check", lambda u, p: True)
    client.post("/api/users", json={"username": "anna", "role": "nutzer"})
    anna = _gast()
    anna.post("/api/login", json={"username": "anna", "password": "x"})
    assert client.get("/api/settings").json() == erwartet
    assert anna.get("/api/settings").json() == {**erwartet, "api_key": "", "cloud_api_key": ""}
    export = client.get("/api/export")
    assert "GEHEIM" not in export.text and "SCHLUESSEL" not in export.text
    assert {s["key"] for s in export.json()["daten"]["settings"]} == {
        "endpoint", "model", "cloud_endpoint", "cloud_model", "stundensatz", "kanzlei"}


def test_anmeldung_hat_kleine_groessengrenze():
    from fastapi.testclient import TestClient
    from feeagent import schutz
    from feeagent.app import app
    c = TestClient(app, client=("127.0.0.1", 50000))
    koerper = b"x" * (schutz.MAX_ANFRAGE + 1)
    assert c.post("/api/login", content=koerper).status_code == 413
    # Generator = Chunked, also ohne Content-Length
    r = c.post("/api/login", content=iter([koerper]),
               headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_gesperrte_anmeldungen_fuellen_das_protokoll_nicht(test_env):
    import feeagent.db as db
    for _ in range(30):
        assert test_env.post("/api/login", json={"username": "x", "password": "y"}).status_code == 401
    assert sum(a["aktion"] == "login-fehlgeschlagen" for a in db.audit_liste()) == 5
