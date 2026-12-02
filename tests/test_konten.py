"""Eigene Konten: Passwörter, Startpasswort, Befehl, Rennen, Update und Rückkehr."""
import hashlib
import io
import json
import os
import pty
import re
import sqlite3
import subprocess
import sys
import tarfile
import threading
import time
import zipfile
from pathlib import Path

import pytest
from conftest import konto
from fastapi.testclient import TestClient

REPO = Path(__file__).resolve().parent.parent
ALT = "913ee84"  # letzte Version mit Linux-Konten
NEU = "langes neues passwort"
GESPERRT = {"detail": "Bitte zuerst ein eigenes Passwort festlegen"}


def _gast(ip="10.0.0.60"):
    from feeagent import server
    return TestClient(server.app, client=(ip, 5))


def _login(name, passwort="test", ip="10.0.0.60"):
    c = _gast(ip)
    r = c.post("/api/login", json={"username": name, "password": passwort})
    assert r.status_code == 200, r.text
    return c


def _geht(name, passwort):
    import feeagent.auth as auth
    auth._fehlversuche.clear()
    return auth.login(name, passwort, "10.0.0.61") is not None


def _aendern(c, neu=NEU, bisher="test"):
    return c.post("/api/passwort", json={"bisher": bisher, "neu": neu})


@pytest.fixture()
def anna(client):
    konto("anna")
    return _login("anna")


# ---------------------------------------------------------------- Hash

def test_hash_mit_echten_parametern():
    import feeagent.auth as auth
    assert auth.SCRYPT == (2**17, 8, 1)  # ohne test_env gelten die echten Werte
    h = auth.passwort_hash(NEU)
    verfahren, n, r, p, salt, wert = h.split("$")
    assert (verfahren, n, r, p) == ("scrypt", "131072", "8", "1")
    assert len(salt) == 32 and len(wert) == 64 and NEU not in h
    assert auth._passwort_ok(NEU, h) and not auth._passwort_ok(NEU + "x", h)


def test_salt_und_parameter_stehen_im_hash(test_env, monkeypatch):
    import feeagent.auth as auth
    alt = auth.passwort_hash("test")
    assert alt != auth.passwort_hash("test")
    monkeypatch.setattr(auth, "SCRYPT", (2**5, 8, 2))
    assert auth._passwort_ok("test", alt)  # alte Hashes gelten nach einer Änderung weiter
    assert auth.passwort_hash("test").startswith("scrypt$32$8$2$")


def test_unbekannte_konten_rechnen_gleich_viel(test_env, monkeypatch):
    import feeagent.auth as auth
    import feeagent.db as db
    with db.conn() as c:
        c.execute("INSERT INTO users VALUES('ohne','admin')")
    echt, aufrufe = hashlib.scrypt, []

    def scrypt(passwort, *, salt, **k):
        aufrufe.append((len(salt), k))
        return echt(passwort, salt=salt, **k)
    monkeypatch.setattr(hashlib, "scrypt", scrypt)
    for name in ("kanzleichef", "fremd", "ohne", "\ud800", "a\0b"):
        auth._fehlversuche.clear()
        assert auth.login(name, "falsch", "ip") is None
    assert len(aufrufe) == 5 and all(a == aufrufe[0] for a in aufrufe)
    # Der Platzhalter passt zu keinem Passwort
    monkeypatch.setattr(auth, "_scrypt", lambda *a: bytes(32))
    assert auth.login("ohne", "x", "ip") is None and auth.login("fremd", "x", "ip") is None


def test_hoechstens_zwei_berechnungen_gleichzeitig(test_env, monkeypatch):
    import feeagent.auth as auth
    zwei, drei, laufend, hoechstens = threading.Barrier(2), threading.Barrier(3), [], []

    def scrypt(*a, **k):
        laufend.append(1)
        hoechstens.append(len(laufend))
        zwei.wait(5)  # zwei laufen wirklich gleichzeitig …
        try:
            drei.wait(0.2)  # … aber nie drei
        except threading.BrokenBarrierError:
            pass
        zwei.wait(5)
        laufend.pop()
        return bytes(32)
    monkeypatch.setattr(hashlib, "scrypt", scrypt)
    faeden = [threading.Thread(target=auth.login, args=("kanzleichef", "x", f"ip{i}")) for i in range(6)]
    for f in faeden:
        f.start()
    for f in faeden:
        f.join(10)
    assert len(hoechstens) == 6 and max(hoechstens) == 2 and not zwei.broken


def test_regeln_fuer_passwoerter(anna):
    for neu in ("x" * 11, "x" * 129, "ungültig \ud800 zeichen"):
        r = anna.post("/api/passwort", content=json.dumps({"bisher": "test", "neu": neu}).encode(),
                      headers={"Content-Type": "application/json"})
        assert r.status_code == 400, r.text
        assert neu[:11] not in r.text
    assert _aendern(anna, "x" * 12).status_code == 200  # keine Regeln für Zeichenarten
    r = _aendern(anna, "x" * 12, "x" * 12)
    assert r.status_code == 400 and "unterscheiden" in r.json()["detail"]
    zerlegt = "Grüße aus Köln"
    assert _aendern(anna, zerlegt, "x" * 12).status_code == 200
    assert _geht("anna", "Grüße aus Köln")


def test_fehler_wiederholen_nie_das_passwort(client):
    for weg, daten in (("login", {"password": "GEHEIM-123"}), ("login", {"username": "x", "password": ["GEHEIM-123"]}),
                       ("passwort", {"bisher": "GEHEIM-123"}), ("sicherung", {"passwort": ["GEHEIM-123"]})):
        r = client.post(f"/api/{weg}", json=daten)
        assert r.status_code == 422 and "GEHEIM" not in r.text
        assert set(r.json()["detail"][0]) == {"type", "loc", "msg"}


# ---------------------------------------------------------------- Startpasswort

def test_anlegen_und_erzwungener_wechsel(client):
    import feeagent.db as db
    r = client.post("/api/users", json={"username": "anna", "role": "nutzer"}).json()
    start = r["startpasswort"]
    assert re.fullmatch(r"(?:[a-z2-9]{5}-){3}[a-z2-9]{5}", start)
    assert client.get("/api/users").json()["anna"] == {"role": "nutzer", "passwort": "start"}
    anna = _login("anna", start)
    assert anna.get("/api/me").json() == {"user": "anna", "role": "nutzer", "startpasswort": True}
    assert anna.get("/api/mandates").json() == GESPERRT
    assert _aendern(anna, start, start).status_code == 400
    assert anna.get("/api/mandates").status_code == 403
    r = _aendern(anna, NEU, start)
    assert r.json() == {"user": "anna", "role": "nutzer", "startpasswort": False}
    assert anna.get("/api/mandates").status_code == 200
    assert _geht("anna", NEU) and not _geht("anna", start)
    # Nirgends gespeichert, protokolliert oder ausgegeben
    with db.conn() as c:
        dump = "\n".join(c.iterdump())
    hashes = re.findall(r"scrypt\$[^']+", dump)
    assert len(hashes) == 2 and start not in dump and NEU not in dump
    for weg in ("users", "me", "export", "audit", "settings"):
        text = client.get(f"/api/{weg}").text
        assert "scrypt" not in text and start not in text, weg
    assert "passwoerter" not in client.get("/api/export").json()["daten"]
    assert {"nutzer-registrieren", "passwort-geaendert"} <= {
        a["aktion"] for a in client.get("/api/audit").json()}


def test_startpasswort_sperrt_alle_wege(client):
    """Alle Routen der App, nicht nur Beispiele. Auch für Admins."""
    from feeagent import schutz, server
    assert set(schutz.MIT_STARTPASSWORT) == {"/api/me", "/api/passwort", "/api/logout"}
    start = client.post("/api/users", json={"username": "neu", "role": "admin"}).json()["startpasswort"]
    neu = _login("neu", start)
    geprueft = set()
    # openapi() statt app.routes: Dort fehlen je nach FastAPI-Version eingebundene Router
    for pfad, methoden in server.app.openapi()["paths"].items():
        echt = re.sub(r"\{[^}]+\}", "1", pfad)
        if echt in schutz.OFFEN + schutz.MIT_STARTPASSWORT or echt.startswith(schutz.OFFENE_PFADE):
            continue
        for methode in methoden:
            r = neu.request(methode.upper(), echt)
            assert r.status_code == 403 and r.json() == GESPERRT, f"{methode} {pfad}"
            geprueft.add(pfad)
    assert len(geprueft) > 60 and "/api/users/passwort" in geprueft
    # Wege außerhalb der API-Beschreibung und andere Schreibweisen
    for pfad in ("/openapi.json", "/api/me/", "/api/me/x", "/API/ME", "/api/../api/users", "/gibtsnicht"):
        assert neu.get(pfad, follow_redirects=False).json() == GESPERRT, pfad
    for host in ("x/api/me?", "x/static/?", "x/api/me#"):
        assert neu.get("/api/users", headers={"Host": host}).status_code in (400, 403), host
    assert neu.get("/api/me").status_code == 200
    assert neu.post("/api/logout").status_code == 200
    assert neu.get("/api/me").status_code == 401


def test_zuruecksetzen(client, anna):
    r = client.post("/api/users/passwort", json={"username": "anna", "role": ""})
    start = r.json()["startpasswort"]
    assert anna.get("/api/me").status_code == 401  # sofort überall abgemeldet
    assert not _geht("anna", "test") and _geht("anna", start)
    assert client.get("/api/users").json()["anna"]["passwort"] == "start"
    log = client.get("/api/audit").json()
    assert any(a["aktion"] == "passwort-zuruecksetzen" and a["detail"] == "anna" for a in log)
    assert start not in str(log)


def test_verwaltung_der_konten_ist_geschuetzt(client, anna):
    import feeagent.db as db
    ziel = {"username": "anna", "role": "admin"}
    vorher = db.konto("anna")
    assert anna.post("/api/users/passwort", json=ziel).status_code == 403
    assert anna.post("/api/users", json=ziel).status_code == 403
    assert _gast().post("/api/users/passwort", json=ziel).status_code == 401
    # Vorhandene Konten werden nie überschrieben
    assert client.post("/api/users", json=ziel).status_code == 400
    assert db.konto("anna") == vorher
    # Das eigene Passwort nur mit dem bisherigen
    assert client.post("/api/users/passwort",
                       json={"username": "kanzleichef", "role": ""}).status_code == 400
    assert client.post("/api/users/passwort",
                       json={"username": "niemand", "role": ""}).status_code == 404
    assert db.konto("niemand") is None and _geht("kanzleichef", "test")


def test_admin_ohne_passwort_zaehlt_nicht_als_letzter(client):
    import feeagent.auth as auth
    import feeagent.db as db
    with db.conn() as c:
        c.execute("INSERT INTO users VALUES('alt','admin')")
    for aktion in (lambda: auth.remove("kanzleichef"), lambda: auth.set_role("kanzleichef", "nutzer")):
        with pytest.raises(auth.LetzterAdmin):
            aktion()
    assert auth.remove("alt")


# ---------------------------------------------------------------- Eigenes Passwort

def test_aendern_beendet_alle_anderen_sitzungen(client, anna):
    zweite = _login("anna")
    alt = anna.cookies["fee_session"]
    assert _aendern(anna).status_code == 200
    assert anna.cookies["fee_session"] != alt and anna.get("/api/me").status_code == 200
    assert zweite.get("/api/me").status_code == 401
    assert _gast().get("/api/me", headers={"Cookie": f"fee_session={alt}"}).status_code == 401
    assert client.get("/api/me").status_code == 200  # andere Nutzer nicht
    assert _geht("anna", NEU) and not _geht("anna", "test")


def test_versuche_beim_aendern_begrenzt(client, anna, monkeypatch):
    import feeagent.auth as auth
    import feeagent.db as db

    def fehler():
        with db.conn() as c:
            return c.execute("SELECT user, detail FROM audit WHERE aktion="
                             "'passwort-aendern-fehlgeschlagen'").fetchall()
    konto("bob")
    for _ in range(5):
        # Eine eigene Anmeldung setzt den Zähler der IP zurück, nicht den des Nutzers
        _login("bob")
        assert "stimmt nicht" in _aendern(anna, bisher="falsch").json()["detail"]
    _login("bob")
    echt = auth._passwort_ok
    monkeypatch.setattr(auth, "_passwort_ok", lambda *a: pytest.fail("trotz Sperre geprüft"))
    # Auch von einem anderen Gerät und mit dem richtigen Passwort
    woanders = _gast("10.0.0.62")
    woanders.cookies.set("fee_session", anna.cookies["fee_session"])
    for c in (anna, woanders):
        r = _aendern(c)
        assert r.status_code == 400 and "Zu viele Versuche" in r.json()["detail"]
    assert fehler() == [("?", "10.0.0.60")] * 5  # ohne Namen und ohne gesperrte Versuche
    monkeypatch.setattr(auth, "_passwort_ok", echt)
    assert _geht("anna", "test")  # anmelden geht weiter: Das Aussperren hätte sonst Folgen
    jetzt = time.time()
    monkeypatch.setattr(auth.time, "time", lambda: jetzt + auth.SPERRE_S + 5)
    assert _aendern(anna).status_code == 200


def test_ip_sperre_gilt_auch_beim_aendern(client, anna):
    import feeagent.auth as auth
    for _ in range(5):
        assert auth.login("fremd", "x", "10.0.0.60") is None
    assert "Zu viele Versuche" in _aendern(anna).json()["detail"]


# ---------------------------------------------------------------- Rennen

def _neu_angelegt():
    """Gelöscht und mit demselben Namen und Passwort neu angelegt."""
    import feeagent.auth as auth
    assert auth.remove("anna")
    konto("anna")


def _zuruecksetzen():
    import feeagent.auth as auth
    assert auth.zuruecksetzen("anna")


def _entfernen():
    import feeagent.auth as auth
    assert auth.remove("anna")


def _anderswo_aendern():
    assert _aendern(_login("anna", ip="10.0.0.63")).status_code == 200


AKTIONEN = {"aendern": _anderswo_aendern, "zuruecksetzen": _zuruecksetzen,
            "entfernen": _entfernen, "neu-angelegt": _neu_angelegt}


@pytest.mark.parametrize("name", AKTIONEN)
def test_anmeldung_mit_altem_passwort_bleibt_ohne_sitzung(client, anna, monkeypatch, name):
    """Die Aktion läuft vollständig, nachdem das alte Passwort als richtig erkannt wurde."""
    import feeagent.auth as auth
    echt, geprueft, weiter, ergebnis = auth._passwort_ok, threading.Event(), threading.Event(), []

    def pruefung(passwort, gespeichert):
        ok = echt(passwort, gespeichert)
        if threading.current_thread() is faden:
            assert ok
            geprueft.set()
            assert weiter.wait(10)
        return ok
    monkeypatch.setattr(auth, "_passwort_ok", pruefung)
    faden = threading.Thread(target=lambda: ergebnis.append(auth.login("anna", "test", "ip")))
    faden.start()
    assert geprueft.wait(10)
    vorher = set(auth.SESSIONS)
    AKTIONEN[name]()
    weiter.set()
    faden.join(10)
    assert ergebnis == [None]
    gueltig = [t for t in set(auth.SESSIONS) - vorher if auth.session(t)]
    # Beim Ändern bleibt nur die Sitzung, die geändert hat
    assert len(gueltig) == (1 if name == "aendern" else 0)
    assert anna.get("/api/me").status_code == 401


@pytest.mark.parametrize("name", AKTIONEN)
def test_aendern_ueberschreibt_nichts_neueres(client, anna, monkeypatch, name):
    """Die Aktion läuft nach der Prüfung des bisherigen Passworts, vor dem Speichern."""
    import feeagent.auth as auth
    import feeagent.db as db
    echt, stand = auth.passwort_hash, []

    def hash_(passwort):
        if passwort == "passwort aus dem rennen":
            AKTIONEN[name]()
            stand.append(db.konto("anna"))
        return echt(passwort)
    monkeypatch.setattr(auth, "passwort_hash", hash_)
    assert _aendern(anna, "passwort aus dem rennen").status_code == 401
    assert stand == [db.konto("anna")]
    assert anna.get("/api/me").status_code == 401
    assert not _geht("anna", "passwort aus dem rennen")


def test_gleichzeitig_aendern_nur_einer_gewinnt(client, anna, monkeypatch):
    import feeagent.auth as auth
    echt, beide, ergebnis = auth.passwort_hash, threading.Barrier(2), {}

    def hash_(passwort):
        beide.wait(10)  # beide haben das bisherige Passwort schon geprüft
        return echt(passwort)
    monkeypatch.setattr(auth, "passwort_hash", hash_)
    zweite = _login("anna")
    faeden = [threading.Thread(target=lambda c=c, p=p: ergebnis.update({p: (_aendern(c, p).status_code, c)}))
              for c, p in ((anna, "erstes passwort"), (zweite, "zweites passwort"))]
    for f in faeden:
        f.start()
    for f in faeden:
        f.join(10)
    assert sorted(status for status, _ in ergebnis.values()) == [200, 401]
    for passwort, (status, c) in ergebnis.items():
        assert _geht("anna", passwort) == (status == 200)
        assert c.get("/api/me").status_code == status


def test_zuruecksetzen_direkt_nach_dem_aendern(client, anna, monkeypatch):
    import feeagent.auth as auth
    import feeagent.db as db
    echt = db.passwort_aendern
    monkeypatch.setattr(db, "passwort_aendern",
                        lambda *a: echt(*a) and bool(auth.zuruecksetzen("anna")))
    assert _aendern(anna).status_code == 401
    assert not _geht("anna", NEU) and not [
        t for t, s in list(auth.SESSIONS.items()) if s["user"] == "anna" and auth.session(t)]


def test_zuruecksetzen_und_entfernen_hinterlassen_kein_passwort(client, anna):
    """Beide warten aufeinander. Egal wer zuerst schreibt: kein Passwort ohne Nutzer."""
    import feeagent.auth as auth
    import feeagent.db as db
    for _ in range(10):
        start = threading.Barrier(2)
        faeden = [threading.Thread(target=lambda f=f: (start.wait(5), f("anna")))
                  for f in (auth.zuruecksetzen, auth.remove)]
        for f in faeden:
            f.start()
        for f in faeden:
            f.join(10)
        with db.conn() as c:
            assert c.execute("SELECT name FROM passwoerter").fetchall() == [("kanzleichef",)]
        konto("anna")


# ---------------------------------------------------------------- Befehl auf dem Server

def _umgebung(datenbank):
    return {"PATH": os.environ["PATH"], "HOME": str(datenbank.parent), "PYTHONPATH": str(REPO),
            "FEE_DB_PATH": str(datenbank), "PYTHONDONTWRITEBYTECODE": "1", "LANG": "C.UTF-8"}


def _befehl(datenbank, name, *eingaben):
    """python -m feeagent.konto in einem eigenen Prozess mit Terminal: (Code, Ausgabe)."""
    master, slave = pty.openpty()
    p = subprocess.Popen([sys.executable, "-m", "feeagent.konto", name], cwd=REPO,
                         env=_umgebung(datenbank), start_new_session=True,
                         stdin=slave, stdout=slave, stderr=slave)
    os.close(slave)
    ausgabe, offen = b"", list(eingaben)
    while True:
        try:
            teil = os.read(master, 4096)
        except OSError:  # Linux meldet so das Ende
            break
        if not teil:
            break
        ausgabe += teil
        # Erst antworten, wenn die Frage da ist. Vorher wäre das Echo noch an.
        if offen and ausgabe.endswith((b"Zeichen): ", b"wiederholen: ")):
            os.write(master, offen.pop(0).encode() + b"\n")
    os.close(master)
    assert not offen
    return p.wait(30), ausgabe.decode()


def test_befehl_legt_admin_an_und_setzt_ihn_zurueck(client, monkeypatch):
    """Mit echten scrypt-Werten und laufendem Server in diesem Prozess."""
    import feeagent.auth as auth
    import feeagent.db as db
    code, aus = _befehl(db.DB_PATH, "chefin", NEU, NEU)
    assert code == 0 and "als neuer Admin" in aus and str(db.DB_PATH) in aus and NEU not in aus
    assert db.konto("chefin")["hash"].startswith("scrypt$131072$8$1$")
    chefin = _login("chefin", NEU)
    assert chefin.get("/api/me").json() == {"user": "chefin", "role": "admin", "startpasswort": False}
    assert chefin.get("/api/users").status_code == 200
    # Zurücksetzen im laufenden Betrieb beendet alte Sitzungen sofort, andere nicht
    code, aus = _befehl(db.DB_PATH, "chefin", "ganz neues passwort", "ganz neues passwort")
    assert code == 0 and "vorhandenen Admin" in aus and "ganz neues" not in aus
    assert chefin.get("/api/me").status_code == 401
    assert client.get("/api/me").status_code == 200
    assert _geht("chefin", "ganz neues passwort") and not _geht("chefin", NEU)
    log = [(a["aktion"], a["detail"]) for a in client.get("/api/audit").json()
           if a["user"] == "Server-Befehl"]
    assert log == [("passwort-zuruecksetzen", "chefin"), ("nutzer-registrieren", "chefin: admin")]
    with db.conn() as c:
        assert "passwort" not in " ".join(
            str(z) for z in c.execute("SELECT detail FROM audit"))
    # Das gilt auch, wenn dasselbe Passwort noch einmal gesetzt wird
    token = auth.login("chefin", "ganz neues passwort", "ip")["token"]
    assert _befehl(db.DB_PATH, "chefin", "ganz neues passwort", "ganz neues passwort")[0] == 0
    assert auth.session(token) is None


def test_befehl_lehnt_ab(client, anna):
    import feeagent.db as db
    with db.conn() as c:
        vorher = list(c.execute("SELECT * FROM users")), list(c.execute("SELECT * FROM passwoerter"))
    code, aus = _befehl(db.DB_PATH, "anna")  # macht niemanden still zum Admin
    assert code == 1 and "kein Admin" in aus
    assert _befehl(db.DB_PATH, "chef in")[0] == 1
    for eingaben, text in ((("kurz",), "12 bis 128"), ((NEU, NEU + "x"), "verschieden")):
        code, aus = _befehl(db.DB_PATH, "kanzleichef", *eingaben)
        assert code == 1 and text in aus and NEU not in aus
    # Ohne Terminal nie sichtbar abfragen. Argumente für das Passwort gibt es nicht.
    for argumente, text in (["kanzleichef"], "Terminal"), (["kanzleichef", NEU], "unrecognized"):
        r = subprocess.run([sys.executable, "-m", "feeagent.konto", *argumente], cwd=REPO,
                           env=_umgebung(db.DB_PATH), input=f"{NEU}\n{NEU}\n", text=True,
                           capture_output=True, timeout=30, start_new_session=True)
        assert r.returncode and text in r.stderr
    with db.conn() as c:
        assert vorher == (list(c.execute("SELECT * FROM users")),
                          list(c.execute("SELECT * FROM passwoerter")))


def test_ohne_konto_keine_einrichtung_ueber_das_netz(test_env):
    import feeagent.db as db
    with db.conn() as c:
        c.execute("DELETE FROM users")
    leer = test_env.post("/api/login", json={"username": "erster", "password": NEU})
    assert leer.status_code == 401 and db.load_users() == {}
    assert test_env.post("/api/users", json={"username": "x", "role": "admin"}).status_code == 401
    # Gleiche Antwort mit Konten, egal ob es den Namen gibt
    konto("kanzleichef", "admin")
    for name in ("kanzleichef", "erster"):
        r = test_env.post("/api/login", json={"username": name, "password": NEU})
        assert (r.status_code, r.content) == (leer.status_code, leer.content)


# ---------------------------------------------------------------- Sicherung

def test_wiederherstellung_bringt_alte_passwoerter_nicht_neue(client, anna, tmp_path, monkeypatch):
    import feeagent.auth as auth
    import feeagent.db as db
    datei = client.post("/api/sicherung", json={"passwort": ""}).json()["datei"]
    assert _aendern(anna).status_code == 200
    ordner = tmp_path / "zurueck"
    zipfile.ZipFile(datei).extract("feeagent.db", ordner)
    monkeypatch.setattr(db, "DB_PATH", ordner / "feeagent.db")
    assert anna.get("/api/me").status_code == 401  # Sitzung mit neuerem Passwort
    assert _geht("anna", "test") and not _geht("anna", NEU)
    auth.SESSIONS.clear()  # wie nach dem nötigen Neustart
    assert client.get("/api/me").status_code == 401


# ---------------------------------------------------------------- Update und Rückkehr

def test_alte_schreibweise_loescht_passwoerter(client, anna):
    """So speichert die alte Version jede Änderung. Die zusätzliche Tabelle stört sie nicht."""
    import feeagent.db as db
    with db.conn() as c:
        stand = list(c.execute("SELECT name, role FROM users"))
        c.execute("DELETE FROM users")
        c.executemany("INSERT INTO users VALUES(?,?)", stand)
    assert {u["passwort"] for u in db.load_users().values()} == {"fehlt"}
    assert anna.get("/api/me").status_code == client.get("/api/me").status_code == 401
    assert not _geht("kanzleichef", "test")


@pytest.fixture()
def alte_version(tmp_path):
    """Führt Code mit der echten alten Version in einem eigenen Prozess aus (Linux-Konten ersetzt)."""
    r = subprocess.run(["git", "archive", ALT, "feeagent", "web"], cwd=REPO, capture_output=True)
    if r.returncode:
        pytest.skip(f"Version {ALT} ist nicht im Git-Verlauf")
    ordner = tmp_path / "alt"
    with tarfile.open(fileobj=io.BytesIO(r.stdout)) as t:
        t.extractall(ordner, filter="data")
    datenbank = tmp_path / "update" / "feeagent.db"
    datenbank.parent.mkdir()

    def ausfuehren(code):
        kopf = ("from feeagent import auth, db\nfrom feeagent.app import app\n"
                "from fastapi.testclient import TestClient\n"
                f"assert db.__file__.startswith({str(ordner)!r})\n"
                "auth.pam_check = lambda u, p: p == 'linux'\n"
                "c = TestClient(app, client=('10.0.0.51', 5))\n"
                "login = lambda n: c.post('/api/login', json={'username': n, 'password': 'linux'}).status_code\n")
        env = {**_umgebung(datenbank), "PYTHONPATH": str(ordner), "FEE_HOST_IP": "10.0.0.5",
               "FEE_MANDATE_DIR": str(tmp_path / "update" / "mandate")}
        r = subprocess.run([sys.executable, "-c", kopf + code], cwd=ordner, env=env,
                           capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stderr
    return datenbank, ausfuehren


def test_update_und_rueckkehr_mit_echter_alter_version(test_env, alte_version, monkeypatch):
    import feeagent.db as db
    datenbank, alt = alte_version
    alt("assert login('chefin') == 200\n"
        "for n, r in (('anna', 'nutzer'), ('max', 'admin')):\n"
        "    assert c.post('/api/users', json={'username': n, 'role': r}).status_code == 200\n")
    with sqlite3.connect(datenbank) as c:  # wirklich das alte Schema
        assert not c.execute("SELECT 1 FROM sqlite_master WHERE name='passwoerter'").fetchone()

    # Update: Rollen bleiben, niemand hat ein Passwort
    monkeypatch.setattr(db, "DB_PATH", datenbank)
    assert db.load_users() == {"anna": {"role": "nutzer", "passwort": "fehlt"},
                               "chefin": {"role": "admin", "passwort": "fehlt"},
                               "max": {"role": "admin", "passwort": "fehlt"}}
    for passwort in ("linux", "", "x"):
        assert not _geht("chefin", passwort)
    assert _befehl(datenbank, "chefin", NEU, NEU)[0] == 0  # vorhandenen Admin reaktivieren
    chefin = _login("chefin", NEU)
    start = chefin.post("/api/users/passwort", json={"username": "anna", "role": ""}).json()["startpasswort"]
    anna = _login("anna", start)
    assert _aendern(anna, "annas passwort", start).status_code == 200

    # Zurück und wieder vor, ohne Nutzer zu ändern: Passwörter gelten weiter
    alt("assert login('anna') == 200 and c.get('/api/users').status_code == 403\n"
        "assert login('chefin') == 200 and len(c.get('/api/users').json()) == 3\n"
        "assert c.get('/api/export').status_code == 200 and 'scrypt' not in c.get('/api/export').text\n")
    db._bereit.discard(datenbank)  # wie nach einem Neustart
    assert _geht("anna", "annas passwort") and _geht("chefin", NEU)

    # Zurück und anna durch ein anderes Konto mit gleichem Namen ersetzt
    alt("assert login('chefin') == 200\n"
        "assert c.post('/api/users/remove', json={'username': 'anna', 'role': ''}).status_code == 200\n"
        "assert c.post('/api/users', json={'username': 'anna', 'role': 'admin'}).status_code == 200\n"
        "assert login('anna') == 200\n")
    db._bereit.discard(datenbank)
    assert db.load_users()["anna"] == {"role": "admin", "passwort": "fehlt"}
    assert not _geht("anna", "annas passwort") and not _geht("chefin", NEU)
    assert anna.get("/api/me").status_code == chefin.get("/api/me").status_code == 401
    with db.conn() as c:
        assert c.execute("SELECT COUNT(*) FROM passwoerter").fetchone() == (0,)
    assert _befehl(datenbank, "chefin", NEU, NEU)[0] == 0
    assert _geht("chefin", NEU)


def test_eigene_anmeldung_hebt_sperre_fuer_fremdes_konto_nicht_auf(test_env):
    """Sonst ließen sich mit einem eigenen Konto fremde Passwörter unbegrenzt raten."""
    from feeagent import auth, db
    for name in ("chefin", "kollege"):
        assert db.admin_setzen(name, auth.passwort_hash("richtig " + name))
    for _ in range(auth.MAX_FEHL):
        assert auth.login("chefin", "geraten", "10.0.0.60") is None
        assert auth.login("kollege", "richtig kollege", "10.0.0.60")
    assert auth.login("chefin", "richtig chefin", "10.0.0.60") is None
    assert auth.login("chefin", "richtig chefin", "10.0.0.61"), "anderes Gerät nie mitsperren"
    assert "chefin" not in repr(auth._fehlversuche)
