"""Tests zu Runde 3: Rechnungsdaten/XRechnung, verschlüsselte Sicherung, HTTPS."""
import os
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest
from conftest import EMPFAENGER, KANZLEI, stammdaten

REPO = Path(__file__).resolve().parent.parent


def _rechnung(client, minuten=(10, 25), **kanzlei):
    client.post("/api/mandates", json={"slug": "tf", "anzeigename": "T"})
    stammdaten(client, "tf", **kanzlei)
    for i, m in enumerate(minuten):
        client.post("/api/mandates/tf/zeiten",
                    json={"datum": f"2026-11-{20 - i}", "minuten": m, "text": f"A & B <{i}>\x01"})
    client.post("/api/mandates/tf/zeiten/abrechnen")
    return client.post("/api/mandates/tf/rechnungen", json={"stundensatz": "200,50"})


def test_summen_und_steuer(client):
    d = _rechnung(client).json()["daten"]
    # 25 min = 83,54 (83,5417); 10 min = 33,42 (33,4167)
    assert [p["betrag"] for p in d["positionen"]] == [83.54, 33.42]
    assert (d["netto"], d["ust"], d["brutto"]) == (116.96, 22.22, 139.18)
    assert (d["von"], d["bis"]) == ("2026-11-19", "2026-11-20")


def test_kleinunternehmer_ohne_steuer(client):
    r = _rechnung(client, steuer="klein").json()
    assert r["daten"]["ust"] == 0 and r["daten"]["brutto"] == r["daten"]["netto"]
    druck = client.get(f"/api/mandates/tf/rechnungen/{r['id']}/druck").text
    assert "§ 19 UStG" in druck and "19 % Umsatzsteuer" not in druck


def test_alte_rechnung_bleibt_unveraendert(client):
    rid = _rechnung(client).json()["id"]
    urls = [f"/api/mandates/tf/rechnungen/{rid}/{x}" for x in ("druck", "xrechnung")]
    vorher = [client.get(u).text for u in urls]
    stammdaten(client, "tf", name="Neue Kanzlei", steuer="klein")
    client.put("/api/mandates/tf/empfaenger", json={**EMPFAENGER, "name": "Anderer"})
    assert [client.get(u).text for u in urls] == vorher
    for pflicht in ("Testweg 1", "Beispielallee 2", "123/456/78901", "116,96 €",
                    "22,22 €", "139,18 €", "19.11.2026 bis 20.11.2026"):
        assert pflicht in vorher[0], pflicht


@pytest.mark.parametrize("feld,wert", [
    ("name", ""), ("plz", "1234"), ("iban", "DE89370400440532013001"), ("steuer", ""),
    ("ust_id", "DE1"), ("email", "kaputt"), ("telefon", "ab")])
def test_pflichtangaben(client, feld, wert):
    r = _rechnung(client, **{feld: wert})
    assert r.status_code == 400 and "Kanzlei" in r.json()["detail"]
    assert client.get("/api/mandates/tf/rechnungen").json() == []


def test_steuernummer_oder_ust_id():
    from feeagent import xrechnung
    k = {**KANZLEI, "iban": KANZLEI["iban"].replace(" ", "")}
    assert xrechnung.fehler(k, EMPFAENGER) == []
    assert xrechnung.fehler({**k, "ust_id": ""}, EMPFAENGER) == []
    assert xrechnung.fehler({**k, "ust_id": "", "steuernummer": ""}, EMPFAENGER)


def test_xrechnung_braucht_email_und_daten(client):
    import feeagent.db as db
    rid = _rechnung(client).json()["id"]
    url = f"/api/mandates/tf/rechnungen/{rid}"
    with db.conn() as c:
        c.execute("UPDATE rechnungen SET daten=json_set(daten, '$.empfaenger.email', '')")
    assert client.get(url + "/xrechnung").status_code == 409
    with db.conn() as c:
        c.execute("UPDATE rechnungen SET daten=NULL")  # Rechnung aus alter Version
    assert client.get(url).status_code == 200
    for x in ("xrechnung", "druck"):
        assert client.get(f"{url}/{x}").status_code == 409


def test_kanzleidaten_nur_admin(client, monkeypatch):
    import feeagent.auth as auth
    from fastapi.testclient import TestClient
    from feeagent import server
    _rechnung(client)
    client.post("/api/users", json={"username": "anna", "role": "nutzer"})
    monkeypatch.setattr(auth, "pam_check", lambda u, p: True)
    anna = TestClient(server.app, client=("10.0.0.52", 5))
    anna.post("/api/login", json={"username": "anna", "password": "x"})
    assert anna.get("/api/kanzlei").status_code == 403
    assert anna.put("/api/kanzlei", json=KANZLEI).status_code == 403
    assert "kanzlei" not in anna.get("/api/settings").json()


# ---------------------------------------------------------------- Sicherung

@pytest.mark.skipif(not shutil.which("gpg"), reason="gpg fehlt")
def test_verschluesselte_sicherung_komplett_wiederherstellen(client, tmp_path):
    _rechnung(client)
    client.post("/api/mandates/tf/documents",
                files={"file": ("ä.txt", "Grüße".encode(), "text/plain")})
    passwort = "Prüf-Passwort 2026"
    assert client.post("/api/sicherung", json={"passwort": "kurz"}).status_code == 400
    assert client.post("/api/sicherung", json={"passwort": "x" * 12 + "\n"}).status_code == 400
    r = client.post("/api/sicherung", json={"passwort": passwort}).json()
    datei = Path(r["datei"])
    assert r["verschluesselt"] and datei.name.endswith(".zip.gpg")
    assert datei.stat().st_mode & 0o077 == 0 and not zipfile.is_zipfile(datei)
    assert [p.name for p in datei.parent.iterdir()] == [datei.name]  # kein Klartext übrig

    home = tmp_path / "g"
    home.mkdir(mode=0o700)

    def entschluesseln(pw, ziel):
        return subprocess.run(
            ["gpg", "--batch", "--quiet", "--homedir", str(home), "--no-symkey-cache",
             "--pinentry-mode", "loopback", "--passphrase-fd", "0",
             "--output", str(ziel), "--decrypt", str(datei)],
            input=pw.encode() + b"\n", capture_output=True).returncode
    try:
        assert entschluesseln("falsches Passwort", tmp_path / "x.zip") != 0
        assert entschluesseln(passwort, tmp_path / "ok.zip") == 0
    finally:
        subprocess.run(["gpgconf", "--homedir", str(home), "--kill", "all"])

    # Wie in der README: in leeren Ordner entpacken und FEE-Agent damit starten
    neu = tmp_path / "neu"
    with zipfile.ZipFile(tmp_path / "ok.zip") as z:
        z.extractall(neu)
    aus = subprocess.run(
        [sys.executable, "-c",
         "from feeagent import agent, db, server\n"
         "print(db.rechnungen('tf')[0]['betrag'], [m['slug'] for m in agent.list_mandates()],"
         " (agent.MANDATE_DIR/'tf'/'dokumente'/'ä.txt').read_text())"],
        env={**os.environ, "FEE_DB_PATH": str(neu / "feeagent.db"),
             "FEE_MANDATE_DIR": str(neu / "mandate")},
        cwd=REPO, capture_output=True, text=True, check=True).stdout
    assert aus.strip() == "116.96 ['tf'] Grüße"


# ---------------------------------------------------------------- HTTPS

def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(not shutil.which("openssl"), reason="openssl fehlt")
def test_https_und_lokales_http_in_einem_prozess(tmp_path):
    tls = tmp_path / "tls"
    env = {**os.environ, "FEE_TLS_DIR": str(tls)}
    subprocess.run(["sh", "tls.sh", "127.0.0.2"], cwd=REPO, env=env, check=True,
                   capture_output=True)
    assert (tls / "key.pem").stat().st_mode & 0o077 == 0
    assert sorted(p.name for p in tls.iterdir()) == ["cert.pem", "key.pem"]
    http, https = _port(), _port()
    env |= {"FEE_DB_PATH": str(tmp_path / "f.db"), "FEE_MANDATE_DIR": str(tmp_path / "m"),
            "FEE_AGENT_PORT": str(http), "FEE_TLS_PORT": str(https), "FEE_BIND": "127.0.0.2",
            "FEE_TLS_CERT": str(tls / "cert.pem"), "FEE_TLS_KEY": str(tls / "key.pem")}
    p = subprocess.Popen([sys.executable, "-m", "feeagent.server"], cwd=REPO, env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ctx = ssl.create_default_context(cafile=str(tls / "cert.pem"))

    def status(url):
        return urllib.request.urlopen(url, timeout=3, context=ctx
                                      if url.startswith("https") else None).status
    try:
        for _ in range(60):
            try:
                assert status(f"https://127.0.0.2:{https}/") == 200
                break
            except urllib.error.URLError:
                time.sleep(0.2)
        assert status(f"https://127.0.0.2:{https}/") == 200  # Zertifikat wird geprüft
        assert status(f"http://127.0.0.1:{http}/") == 200
        with pytest.raises(urllib.error.URLError):           # kein HTTP im Netzwerk
            status(f"http://127.0.0.2:{http}/")
    finally:
        p.terminate()
        p.wait(10)  # beide Ports müssen gemeinsam sauber beenden


def test_https_mit_fehlendem_schluessel_startet_nicht(tmp_path):
    env = {**os.environ, "FEE_DB_PATH": str(tmp_path / "f.db"), "FEE_AGENT_PORT": str(_port()),
           "FEE_TLS_PORT": str(_port()), "FEE_TLS_CERT": str(tmp_path / "fehlt.pem")}
    r = subprocess.run([sys.executable, "-m", "feeagent.server"], cwd=REPO, env=env,
                       capture_output=True, timeout=20)
    assert r.returncode != 0
