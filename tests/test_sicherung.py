"""Automatische verschlüsselte Sicherungen: Bauen, Prüfen, Schlüssel, Ziel, Zeitplan, Aufbewahrung.

Alle GPG-Schlüssel sind Wegwerfschlüssel in eigenen Temp-Ordnern.
"""
import errno
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO = Path(__file__).resolve().parent.parent
JS = REPO / "web" / "static" / "js"
GEHEIM = "KLARTEXT-MARKE-4711"
TAG = 86400

brauchtgpg = pytest.mark.skipif(not shutil.which("gpg"), reason="gpg fehlt")


# ---------------------------------------------------------------- Wegwerfschlüssel

def _gpg(home, *args, eingabe=None):
    return subprocess.run(
        ["gpg", "--homedir", str(home), "--batch", "--quiet", "--no-tty",
         "--pinentry-mode", "loopback", "--passphrase", "", *args],
        input=eingabe, capture_output=True, timeout=120)


def _export(home, *wer, geheim=False):
    r = _gpg(home, "--armor", "--export-secret-keys" if geheim else "--export", *wer)
    assert r.returncode == 0 and r.stdout
    return r.stdout.decode()


def _fpr(home, wer):
    zeilen = _gpg(home, "--with-colons", "--list-keys", wer).stdout.decode().splitlines()
    return next(z.split(":")[9] for z in zeilen if z.startswith("fpr"))


@pytest.fixture(scope="module")
def keys(tmp_path_factory):
    home = tmp_path_factory.mktemp("g")  # kurzer Pfad: Der Socket des Agenten hat eine Längengrenze
    home.chmod(0o700)
    try:
        # Nur „default" erzeugt auch einen Unterschlüssel zum Verschlüsseln
        for name, *art in (("gut", "default", "default", "1y"), ("sig", "ed25519", "sign", "1y"),
                           ("weg", "default", "default", "1y"),
                           ("zweiter", "default", "default", "1y")):
            r = _gpg(home, "--quick-generate-key", f"{name}@example.invalid", *art)
            assert r.returncode == 0, r.stderr
        r = _gpg(home, "--faked-system-time", "20240101T000000", "--quick-generate-key",
                 "alt@example.invalid", "default", "default", "30d")
        assert r.returncode == 0, r.stderr
        widerruf = home / "openpgp-revocs.d" / (_fpr(home, "weg@") + ".rev")
        text = widerruf.read_text().replace(":-----BEGIN", "-----BEGIN")
        assert _gpg(home, "--import", eingabe=text.encode()).returncode == 0
        yield {"home": home, "fpr": _fpr(home, "gut@"),
               **{n: _export(home, n + "@") for n in ("gut", "sig", "alt", "weg", "zweiter")},
               "zwei": _export(home, "gut@", "sig@"), "privat": _export(home, "gut@", geheim=True)}
    finally:
        subprocess.run(["gpgconf", "--homedir", str(home), "--kill", "all"],
                       capture_output=True, timeout=30)


# ---------------------------------------------------------------- Hilfen

@pytest.fixture()
def fall(client):
    import feeagent.agent as agent
    assert client.post("/api/mandates", json={"slug": "geheimfall", "anzeigename": "G"}).status_code == 200
    p = agent.mandate_path("geheimfall")
    (p / "dokumente" / "brief.txt").write_text(GEHEIM)
    return p


@pytest.fixture()
def ziel(tmp_path, monkeypatch):
    """Zielordner; der Datenträger gilt als ein anderer als der von Datenbank und Fällen."""
    from feeagent import sicherungsziel
    p = tmp_path / "nas"
    p.mkdir()
    monkeypatch.setenv("FEE_BACKUP_EXTERN", str(p))
    monkeypatch.setattr(sicherungsziel, "_geraete", lambda mandate_dir: set())
    return p


def _warten():
    for t in threading.enumerate():
        if t.name == "autosicherung":
            t.join(60)
            assert not t.is_alive()


def _ziel_einrichten(client):
    assert client.post("/api/sicherung/ziel").status_code == 202
    _warten()
    s = client.get("/api/sicherung/status").json()
    assert s["ziel_laeuft"] is False
    return s["ziel_fehler"]


def _schluessel(client, keys):
    r = client.post("/api/sicherung/schluessel/pruefen", json={"text": keys["gut"]}).json()
    assert r["fingerabdruck"] == keys["fpr"]
    return client.put("/api/sicherung/schluessel", json={
        "text": keys["gut"], "fingerabdruck": keys["fpr"], "verglichen": True})


def _code(client, keys):
    nachricht = client.post("/api/sicherung/code").json()["nachricht"]
    r = _gpg(keys["home"], "--decrypt", eingabe=nachricht.encode())
    assert r.returncode == 0, r.stderr
    return r.stdout.decode().strip()


@pytest.fixture()
def auto(client, fall, ziel, keys):
    """Vollständig eingerichtet und eingeschaltet, wie über die Oberfläche."""
    assert _schluessel(client, keys).status_code == 200
    assert client.post("/api/sicherung/code/pruefen",
                       json={"code": _code(client, keys)}).status_code == 200
    assert _ziel_einrichten(client) == ""
    assert client.put("/api/sicherung/aktiv", json={"aktiv": True}).status_code == 200
    return ziel


@pytest.fixture()
def auto_ohne_gpg(client, fall, ziel, monkeypatch):
    """Eingeschaltet, Verschlüsselung durch eine Attrappe ersetzt (schnell)."""
    import feeagent.db as db
    from feeagent import schluessel
    monkeypatch.setattr(schluessel, "verschluesseln", lambda text, fpr, quelle, z, **k:
                        z.write_bytes(b"ATTRAPPE" + os.urandom(500)))
    assert _ziel_einrichten(client) == ""
    db.autosicherung_aendern(lambda cfg: cfg.update(
        schluessel="S", fingerabdruck="F", bestaetigt_am=1, aktiv=True,
        aktiv_seit=int(time.time())))
    return ziel


def _sichern():
    """Ein Lauf im selben Thread; liefert den neuesten Eintrag."""
    import feeagent.db as db
    from feeagent import autosicherung
    with autosicherung.lauf_sperre:
        autosicherung._lauf("sofort")
    return db.sicherungen()[0]


def _bauen(tmp_path):
    from feeagent import agent, sicherung
    with sicherung.sperre, sicherung.arbeitsordner() as td:
        fertig = sicherung.bauen(td, agent.MANDATE_DIR, sicherung.sicherungsordner(), faktor=2)
        return Path(shutil.copy(fertig, tmp_path / "bau.zip"))


def _arbeit_leer():
    import feeagent.db as db
    p = db.DB_PATH.parent / "sicherung-arbeit"
    return not p.exists() or list(p.iterdir()) == []


def _auf_ziel(ziel):
    return sorted(p.name for p in ziel.iterdir() if p.name != ".fee-agent-ziel")


# ---------------------------------------------------------------- Bauen

def test_bauen_mit_manifest_und_leeren_ordnern(client, fall, tmp_path):
    import feeagent.agent as agent
    from feeagent import sicherung
    (fall / "notizen" / "leer").mkdir()
    (fall / "verweis").symlink_to("/etc/hostname")
    (fall / "ordnerverweis").symlink_to("/etc")
    rest = agent.MANDATE_DIR / "_archiv" / ".geloescht-abc"
    rest.mkdir(parents=True)
    (rest / "x").write_text("gelöschter Fall")
    z = _bauen(tmp_path)
    with zipfile.ZipFile(z) as f:
        namen, m = set(f.namelist()), json.loads(f.read("manifest.json"))
    assert "mandate/geheimfall/notizen/leer/" in namen & set(m["ordner"])
    assert not [n for n in namen if "verweis" in n or "geloescht" in n]
    brief = m["dateien"]["mandate/geheimfall/dokumente/brief.txt"]
    assert brief == {"bytes": len(GEHEIM), "sha256": hashlib.sha256(GEHEIM.encode()).hexdigest()}
    assert m["format"] == 1 and m["tabellen"]["mandate_meta"] == 1 and m["erstellt"]
    assert sicherung.probe(z)["dateien"] == len(m["dateien"])
    with zipfile.ZipFile(z) as f:
        f.extractall(tmp_path / "neu")
    assert (tmp_path / "neu" / "mandate" / "geheimfall" / "notizen" / "leer").is_dir()
    assert _arbeit_leer()


def test_arbeitsordner_und_datenbank_nie_in_der_sicherung(client, fall, tmp_path, monkeypatch):
    """Auch wenn die Datenbank im Fallordner liegt."""
    import feeagent.agent as agent
    monkeypatch.setattr(agent, "MANDATE_DIR", tmp_path)
    client.post("/api/sicherung")
    datei = client.post("/api/sicherung").json()["datei"]
    with zipfile.ZipFile(datei) as f:
        namen = f.namelist()
    assert "mandate/mandate/geheimfall/MANDAT.md" in namen
    assert not [n for n in namen if "sicherung" in n or n.startswith("mandate/feeagent.db")]
    assert (tmp_path / "sicherung-arbeit").stat().st_mode & 0o777 == 0o700


@pytest.mark.skipif(os.getuid() == 0, reason="root darf alles lesen")
def test_unlesbarer_ordner_bricht_laut_ab(client, fall):
    (fall / "notizen").chmod(0)
    try:
        r = client.post("/api/sicherung")
    finally:
        (fall / "notizen").chmod(0o700)
    assert r.status_code == 500 and "Permission denied" in r.json()["detail"]
    assert "geheimfall" not in r.text and _arbeit_leer()
    assert client.post("/api/sicherung").status_code == 200


def test_sonderdatei_wird_abgelehnt(client, fall):
    os.mkfifo(fall / "rohr")
    r = client.post("/api/sicherung")
    assert r.status_code == 500 and "Sonderdatei" in r.text and "geheimfall" not in r.text


@pytest.mark.parametrize("dauerhaft", [False, True])
def test_datei_aendert_sich_beim_kopieren(client, fall, tmp_path, monkeypatch, dauerhaft):
    from feeagent import sicherung
    brief, echt, mal = fall / "dokumente" / "brief.txt", sicherung._stand, []

    def stand(st):
        # gleich lange Änderung zwischen den Vergleichen: nur mtime_ns verrät sie
        if st.st_ino == brief.stat().st_ino and (dauerhaft or not mal):
            mal.append(1)
            os.utime(brief, ns=(0, 10**18 + len(mal)))
        return echt(st)
    monkeypatch.setattr(sicherung, "_stand", stand)
    if dauerhaft:
        with pytest.raises(sicherung.SicherungsFehler, match="ändert sich gerade"):
            _bauen(tmp_path)
    else:
        assert sicherung.probe(_bauen(tmp_path))
    assert mal and _arbeit_leer()


@pytest.mark.parametrize("dauerhaft", [False, True])
def test_verschobener_fall_geht_nicht_verloren(client, fall, tmp_path, monkeypatch, dauerhaft):
    from feeagent import agent, sicherung
    echt, mal = sicherung._packen, []

    def packen(*a):
        echt(*a)
        if dauerhaft or not mal:
            mal.append(1)
            (agent.MANDATE_DIR / f"neu{len(mal)}").mkdir()
    monkeypatch.setattr(sicherung, "_packen", packen)
    if dauerhaft:
        with pytest.raises(sicherung.SicherungsFehler, match="verschoben"):
            _bauen(tmp_path)
        assert len(mal) == 3
    else:
        with zipfile.ZipFile(_bauen(tmp_path)) as z:
            assert "mandate/neu1/" in z.namelist()


def test_zu_wenig_platz_wird_vorher_erkannt(client, fall, monkeypatch):
    from feeagent import sicherung
    monkeypatch.setattr(sicherung, "_packen", lambda *a: pytest.fail("nicht anfangen"))
    monkeypatch.setattr(shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10, 9, 1))
    r = client.post("/api/sicherung")
    assert r.status_code == 500 and "Zu wenig freier Speicher" in r.text


def test_voller_datentraeger_hinterlaesst_nichts(client, fall, monkeypatch):
    from feeagent import sicherung

    def voll(*a):
        raise OSError(errno.ENOSPC, "voll", "/pfad/geheimfall/x")
    monkeypatch.setattr(sicherung, "_kopieren", voll)
    r = client.post("/api/sicherung")
    assert r.status_code == 500 and "Kein Speicherplatz" in r.text and "geheimfall" not in r.text
    assert _arbeit_leer() and list(sicherung.sicherungsordner().iterdir()) == []


def test_nur_eigene_reste_werden_aufgeraeumt(client, fall):
    from feeagent import sicherung
    arbeit = sicherung._arbeit()
    (arbeit / "lauf-alt").mkdir()
    (arbeit / "lauf-alt" / "klartext").write_text("x")
    (arbeit / "fremd").mkdir()
    (arbeit / "lauf-datei").write_text("x")
    (arbeit / "lauf-verweis").symlink_to(fall)
    with sicherung.arbeitsordner() as aktiv:  # gehört zu einem laufenden Vorgang
        assert client.post("/api/sicherung").status_code == 200
        assert aktiv.is_dir()
    assert sorted(p.name for p in arbeit.iterdir()) == ["fremd", "lauf-datei", "lauf-verweis"]
    assert (fall / "MANDAT.md").exists()


def test_zweite_sicherung_und_loeschen_warten_nicht(client, fall):
    from feeagent import sicherung
    name = client.delete("/api/mandates/geheimfall").json()["archiv"].rsplit("/", 1)[1]
    weg = {"bestaetigung": "geheimfall", "grund": "test"}
    with sicherung.sperre:
        assert client.post("/api/sicherung").status_code == 409
        r = client.request("DELETE", f"/api/archiv/{name}", json=weg)
        assert r.status_code == 409 and "Sicherung" in r.text
        assert [a["name"] for a in client.get("/api/archiv").json()] == [name]
    assert client.post("/api/sicherung").status_code == 200
    assert client.request("DELETE", f"/api/archiv/{name}", json=weg).status_code == 200
    assert not sicherung.sperre.locked()


def test_automatisch_nie_ohne_faelle(client, auto_ohne_gpg, fall):
    """Ein nicht eingehängter Fallordner darf gute Sicherungen nicht verdrängen."""
    import feeagent.agent as agent
    agent.MANDATE_DIR.rename(agent.MANDATE_DIR.with_name("weg"))
    assert "Fallordner fehlt" in _sichern()["fehler"]
    agent.MANDATE_DIR.mkdir()
    assert "Fallordner fehlt oder ist leer" in _sichern()["fehler"]
    assert _auf_ziel(auto_ohne_gpg) == []


# ---------------------------------------------------------------- Prüfen

def _umbauen(quelle, ziel, aendern):
    """ZIP neu schreiben; aendern(dateien, manifest) passt Inhalt und Verzeichnis an."""
    with zipfile.ZipFile(quelle) as z:
        dateien = [[n, z.read(n)] for n in z.namelist() if n != "manifest.json"]
        manifest = json.loads(z.read("manifest.json"))
    aendern(dateien, manifest)
    with zipfile.ZipFile(ziel, "w") as z:
        for name, inhalt in dateien:
            z.writestr(name, inhalt)
        if manifest is not None:
            z.writestr("manifest.json", json.dumps(manifest))
    return ziel


def _eintragen(d, m, name, inhalt):
    d.append([name, inhalt])
    m["dateien"][name] = {"bytes": len(inhalt), "sha256": hashlib.sha256(inhalt).hexdigest()}


def _db_ersetzen(d, m, inhalt):
    i = next(i for i, (n, _) in enumerate(d) if n == "feeagent.db")
    d.pop(i)
    _eintragen(d, m, "feeagent.db", inhalt)


MANIPULATIONEN = {
    "fehlt": (lambda d, m: d.pop(), "stimmen nicht überein"),
    "veraendert": (lambda d, m: d[-1].__setitem__(1, b"X" * len(d[-1][1])), "verändert"),
    "laenge": (lambda d, m: d[-1].__setitem__(1, d[-1][1] + b"X"), "falsche Größe"),
    "zusaetzlich": (lambda d, m: d.append(["mandate/extra", b"x"]), "stimmen nicht überein"),
    "ordner": (lambda d, m: m["ordner"].pop(), "stimmen nicht überein"),
    "hoch": (lambda d, m: _eintragen(d, m, "../boese", b"x"), "unsicher"),
    "absolut": (lambda d, m: _eintragen(d, m, "/tmp/boese", b"x"), "unsicher"),
    "punkt": (lambda d, m: _eintragen(d, m, "mandate/./x", b"x"), "unsicher"),
    "doppelt": (lambda d, m: d.append(list(d[-1])), "doppelte"),
    "zeilen": (lambda d, m: m["tabellen"].update(users=99), "Datenbankeinträge"),
    "tabelle": (lambda d, m: m["tabellen"].pop("users"), "Datenbankeinträge"),
    "format": (lambda d, m: m.update(format=2), "unbekannt"),
    "kaputte db": (lambda d, m: _db_ersetzen(d, m, b"keine Datenbank" * 100), "beschädigt"),
    "kaputtes manifest": (lambda d, m: m.pop("dateien"), "beschädigt"),
}


@pytest.mark.filterwarnings("ignore:Duplicate name")
@pytest.mark.parametrize("art", MANIPULATIONEN)
def test_probe_erkennt_manipulation(client, fall, tmp_path, art):
    from feeagent import sicherung
    aendern, text = MANIPULATIONEN[art]
    z = _umbauen(_bauen(tmp_path), tmp_path / "neu.zip", aendern)
    with pytest.raises(sicherung.SicherungsFehler, match=text):
        sicherung.probe(z)
    assert not (tmp_path.parent / "boese").exists() and not Path("/tmp/boese").exists()
    assert not [p for p in tmp_path.iterdir() if p.name.startswith("pruefung-")]


def test_probe_lehnt_verknuepfung_riesengroesse_und_kaputte_zip_ab(client, fall, tmp_path,
                                                                  monkeypatch):
    from feeagent import sicherung
    z = _bauen(tmp_path)
    link = zipfile.ZipInfo("mandate/link")
    link.external_attr = 0o120777 << 16
    mit_link = tmp_path / "link.zip"
    shutil.copy(z, mit_link)
    with zipfile.ZipFile(mit_link, "a") as f:
        f.writestr(link, "/etc/passwd")
    with pytest.raises(sicherung.SicherungsFehler, match="Verknüpfungen"):
        sicherung.probe(mit_link)
    halb = tmp_path / "halb.zip"
    halb.write_bytes(z.read_bytes()[:-100])
    with pytest.raises(sicherung.SicherungsFehler, match="beschädigt"):
        sicherung.probe(halb)
    with pytest.raises(sicherung.SicherungsFehler, match="nicht möglich"):
        sicherung.probe(tmp_path / "fehlt.zip")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10, 9, 1))
    with pytest.raises(sicherung.SicherungsFehler, match="Zu wenig freier Speicher"):
        sicherung.probe(z)


def test_kommandozeile_ohne_web_und_ohne_spuren(client, fall, tmp_path):
    import feeagent.db as db
    z = _bauen(tmp_path)
    geraet = tmp_path / "geraet"
    geraet.mkdir()
    shutil.move(z, geraet / "s.zip")
    heim = tmp_path / "heim"
    heim.mkdir()
    # Wie auf dem Schlüsselgerät: ohne FastAPI, mit leerem Heimordner
    code = ("import sys, runpy\n"
            "for m in ('fastapi', 'pydantic', 'starlette', 'uvicorn'): sys.modules[m] = None\n"
            "sys.argv = ['x', '--pruefen', sys.argv[1]]\n"
            "runpy.run_module('feeagent.sicherung', run_name='__main__')\n")
    env = {"PATH": os.environ["PATH"], "HOME": str(heim), "PYTHONPATH": str(REPO),
           "PYTHONDONTWRITEBYTECODE": "1"}
    vorher = db.DB_PATH.read_bytes()

    def pruefen(datei):
        return subprocess.run([sys.executable, "-c", code, str(datei)], env=env, cwd=geraet,
                              capture_output=True, text=True, timeout=60)
    r = pruefen(geraet / "s.zip")
    assert r.returncode == 0 and "Prüfung bestanden" in r.stdout, r.stderr
    (geraet / "kaputt.zip").write_bytes(b"x")
    r = pruefen(geraet / "kaputt.zip")
    assert r.returncode == 1 and "NICHT BESTANDEN" in r.stderr
    assert list(heim.iterdir()) == []
    assert sorted(p.name for p in geraet.iterdir()) == ["kaputt.zip", "s.zip"]
    assert db.DB_PATH.read_bytes() == vorher


# ---------------------------------------------------------------- Schlüssel

@brauchtgpg
def test_schluessel_wird_streng_geprueft(client, keys):
    import feeagent.db as db
    from feeagent import schluessel
    r = schluessel.pruefen(keys["gut"])
    assert r["fingerabdruck"] == keys["fpr"] and len(r["ids"]) == 1
    assert 360 * TAG < r["ablauf"] - time.time() < 370 * TAG
    getarnt = keys["privat"].replace("PRIVATE KEY BLOCK", "PUBLIC KEY BLOCK")
    for text, grund in (
            (keys["privat"], "privater Schlüssel"), (getarnt, "privater Schlüssel"),
            (keys["gut"] + keys["sig"], "genau einen"), (keys["gut"] + keys["privat"], "privater"),
            (keys["zwei"], "genau einen"), (keys["sig"], "nicht .* verschlüsseln"),
            (keys["alt"], "abgelaufen"), (keys["weg"], "widerrufen"),
            ("", "genau einen"), ("Text", "genau einen"), ("x" + keys["gut"], "genau einen"),
            ("-----BEGIN PGP PUBLIC KEY BLOCK-----\n\nAAAA\n-----END PGP PUBLIC KEY BLOCK-----",
             "genau einen")):
        a = client.post("/api/sicherung/schluessel/pruefen", json={"text": text})
        assert a.status_code == 400 and re.search(grund, a.json()["detail"]), (grund, a.text)
        a = client.put("/api/sicherung/schluessel", json={
            "text": text, "fingerabdruck": keys["fpr"], "verglichen": True})
        assert a.status_code == 400
    assert db.autosicherung()["schluessel"] == ""
    gut = {"text": keys["gut"], "fingerabdruck": keys["fpr"], "verglichen": True}
    for falsch, code in (({"verglichen": False}, 422), ({"fingerabdruck": "0" * 40}, 409)):
        assert client.put("/api/sicherung/schluessel", json={**gut, **falsch}).status_code == code
    assert db.autosicherung()["schluessel"] == ""


def test_schluessel_auswertung_zusatzempfaenger_und_ablauf():
    from feeagent import schluessel
    from feeagent.sicherung import SicherungsFehler
    jetzt = int(time.time())

    def zeilen(*schluessel_):
        out = []
        for art, gueltig, ende, rechte in schluessel_:
            z = [art, gueltig, "", "", "ID" + rechte, "", str(ende), "", "", "", "", rechte]
            out += [z, ["fpr"] + [""] * 8 + ["A" * 40]]
        return out
    ab = schluessel._auswerten
    spaet, frueh = jetzt + 9 * TAG, jetzt + 5 * TAG
    assert ab(zeilen(("pub", "-", "", "scSC"), ("sub", "-", "", "e")))["ablauf"] == 0
    assert ab(zeilen(("pub", "-", spaet, "scSC"), ("sub", "-", frueh, "e")))["ablauf"] == frueh
    assert ab(zeilen(("pub", "-", frueh, "scSC"), ("sub", "-", "", "e")))["ablauf"] == frueh
    for falsch, grund in (
            ((("pub", "-", "", "scSC"), ("sub", "-", "", "e"), ("sub", "-", "", "r")), "ADSK"),
            ((("pub", "-", "", "scSC"), ("sub", "e", jetzt - 5, "e")), "nicht"),
            ((("pub", "-", "", "scSC"), ("sub", "r", "", "e")), "nicht"),
            ((("pub", "-", jetzt - 5, "scSC"), ("sub", "-", "", "e")), "abgelaufen")):
        with pytest.raises(SicherungsFehler, match=grund):
            ab(zeilen(*falsch))


@brauchtgpg
def test_verschluesselt_ohne_agent_und_nur_fuer_diesen_schluessel(client, keys, tmp_path,
                                                                 monkeypatch):
    from feeagent import schluessel
    from feeagent.sicherung import SicherungsFehler
    klar, geheim = tmp_path / "klar", tmp_path / "geheim"
    klar.write_text(GEHEIM * 100)
    echt, aufrufe = subprocess.run, []
    monkeypatch.setattr(subprocess, "run", lambda args, **k: aufrufe.append((args, k)) or echt(args, **k))
    schluessel.verschluesseln(keys["gut"], keys["fpr"], klar, geheim)
    monkeypatch.undo()
    assert GEHEIM.encode() not in geheim.read_bytes()
    for args, k in aufrufe:
        assert {"--no-options", "--batch", "--no-autostart", "--disable-dirmngr",
                "--no-auto-key-locate", "--no-auto-key-retrieve"} <= set(args)
        assert str(keys["home"]) not in args and "GNUPGHOME" not in k["env"]
    r = _gpg(keys["home"], "--decrypt", str(geheim))
    assert r.returncode == 0 and r.stdout.decode() == GEHEIM * 100
    geheim.unlink()
    with pytest.raises(SicherungsFehler, match="Fingerabdruck"):
        schluessel.verschluesseln(keys["gut"], "0" * 40, klar, geheim)
    # Ein zweiter Empfänger fällt auf, auch wenn gpg selbst zufrieden ist
    (tmp_path / "zweiter.asc").write_text(keys["zweiter"])
    gpg = schluessel._gpg

    def mit_zweitem(home, *args, **k):
        zusatz = ["--recipient-file", str(tmp_path / "zweiter.asc")] if "--encrypt" in args else []
        return gpg(home, *zusatz, *args, **k)
    monkeypatch.setattr(schluessel, "_gpg", mit_zweitem)
    with pytest.raises(SicherungsFehler, match="nicht nur für den bestätigten"):
        schluessel.verschluesseln(keys["gut"], keys["fpr"], klar, geheim)
    assert not geheim.exists()
    # Ebenso ein einziger, aber falscher Empfänger
    monkeypatch.setattr(schluessel, "_gpg", gpg)
    richtig = schluessel.pruefen(keys["gut"])
    monkeypatch.setattr(schluessel, "pruefen", lambda t: {**richtig, "ids": ["0" * 16]})
    with pytest.raises(SicherungsFehler, match="nicht nur für den bestätigten"):
        schluessel.verschluesseln(keys["gut"], keys["fpr"], klar, geheim)
    assert not geheim.exists()


@brauchtgpg
def test_schluesselbefehle_aus_der_anleitung(tmp_path_factory):
    """Erzeugen, exportieren, verlängern und aus der privaten Kopie wiederherstellen."""
    from feeagent import schluessel
    tmp = tmp_path_factory.mktemp("a")
    eins, zwei = tmp / "1", tmp / "2"
    eins.mkdir(mode=0o700)
    zwei.mkdir(mode=0o700)
    try:
        assert _gpg(eins, "--quick-generate-key", "FEE-Sicherung", "default", "default",
                    "2y").returncode == 0
        fpr = _fpr(eins, "FEE-Sicherung")
        vorher = schluessel.pruefen(_export(eins, fpr))
        assert vorher["fingerabdruck"] == fpr
        assert 700 * TAG < vorher["ablauf"] - time.time() < 740 * TAG
        assert _gpg(eins, "--quick-set-expire", fpr, "3y").returncode == 0
        assert _gpg(eins, "--quick-set-expire", fpr, "3y", "*").returncode == 0
        neu = _export(eins, fpr)
        nachher = schluessel.pruefen(neu)
        assert nachher["fingerabdruck"] == fpr and nachher["ablauf"] > vorher["ablauf"] + 300 * TAG
        klar, geheim = tmp / "klar", tmp / "geheim.gpg"
        klar.write_text(GEHEIM)
        schluessel.verschluesseln(neu, fpr, klar, geheim)
        assert _gpg(zwei, "--import",
                    eingabe=_export(eins, fpr, geheim=True).encode()).returncode == 0
        assert _gpg(zwei, "--decrypt", str(geheim)).stdout.decode() == GEHEIM
    finally:
        for home in (eins, zwei):
            subprocess.run(["gpgconf", "--homedir", str(home), "--kill", "all"],
                           capture_output=True, timeout=30)


@brauchtgpg
def test_kontrollcode(client, keys, ziel, monkeypatch):
    import feeagent.db as db
    from feeagent import schluessel
    assert client.post("/api/sicherung/code").status_code == 400  # noch kein Schlüssel
    assert _schluessel(client, keys).status_code == 200

    def pruefen(code):
        return client.post("/api/sicherung/code/pruefen", json={"code": code}).status_code
    assert pruefen("AAAAA") == 409  # noch kein Code
    code = _code(client, keys)
    assert re.fullmatch(r"([A-Z2-9]{5}-){3}[A-Z2-9]{5}", code)
    gespeichert = json.dumps(db.autosicherung()) + client.get("/api/audit").text
    assert code not in gespeichert and code.replace("-", "") not in gespeichert
    # Zu viele Versuche, auch gleichzeitig
    codes = []
    faeden = [threading.Thread(target=lambda: codes.append(pruefen("FALSCH"))) for _ in range(9)]
    for f in faeden:
        f.start()
    for f in faeden:
        f.join(20)
    assert sorted(codes) == [400] * 5 + [409] * 4
    assert pruefen(code) == 409
    # Abgelaufen, auch bei zurückgestellter Uhr
    code, echt = _code(client, keys), time.time
    for versatz in (schluessel.CODE_GILT_S + 5, -5 * TAG):
        monkeypatch.setattr(schluessel.time, "time", lambda: echt() + versatz)
        assert not schluessel.code_gueltig(db.autosicherung()["code"])
    monkeypatch.setattr(schluessel.time, "time", echt)
    assert db.autosicherung()["bestaetigt_am"] == 0
    assert pruefen(code.lower().replace("-", " ")) == 200
    assert db.autosicherung()["bestaetigt_am"] and db.autosicherung()["code"] is None
    assert pruefen(code) == 409  # nur einmal
    # Ein neuer Schlüssel verwirft Prüfung und Code
    _code(client, keys)
    assert _schluessel(client, keys).status_code == 200
    cfg = db.autosicherung()
    assert (cfg["bestaetigt_am"], cfg["code"], cfg["aktiv"]) == (0, None, False)


@brauchtgpg
def test_einschalten_nur_vollstaendig(client, fall, keys, ziel, monkeypatch):
    def ein():
        return client.put("/api/sicherung/aktiv", json={"aktiv": True})
    assert "Schlüssel" in ein().json()["detail"]
    _schluessel(client, keys)
    assert "Kontrollcode" in ein().json()["detail"]
    client.post("/api/sicherung/code/pruefen", json={"code": _code(client, keys)})
    assert "Sicherungsziel" in ein().json()["detail"]
    assert _ziel_einrichten(client) == ""
    monkeypatch.delenv("FEE_BACKUP_EXTERN")
    assert "FEE_BACKUP_EXTERN" in ein().json()["detail"]
    monkeypatch.setenv("FEE_BACKUP_EXTERN", str(ziel))
    assert client.post("/api/sicherung/jetzt").status_code == 400  # noch aus
    assert ein().status_code == 200
    assert _schluessel(client, keys).status_code == 200  # schaltet wieder aus
    assert client.get("/api/sicherung/status").json()["aktiv"] is False


# ---------------------------------------------------------------- Ziel

def test_ziel_einrichten_regeln(client, fall, tmp_path, monkeypatch):
    import feeagent.agent as agent
    import feeagent.db as db
    from feeagent import sicherungsziel
    assert client.post("/api/sicherung/ziel").status_code == 400  # Variable fehlt
    p = tmp_path / "nas"
    monkeypatch.setenv("FEE_BACKUP_EXTERN", str(p))
    assert "nicht erreichbar" in _ziel_einrichten(client) and not p.exists()  # nie anlegen
    p.mkdir()
    assert "demselben Datenträger" in _ziel_einrichten(client)  # echte Gerätenummern
    assert list(p.iterdir()) == []
    monkeypatch.setattr(sicherungsziel, "_geraete", lambda mandate_dir: set())
    (tmp_path / "verweis").symlink_to(p)
    (p / "innen").mkdir()
    for falsch, text in ((tmp_path / "verweis", "Verknüpfung"),
                         (tmp_path / "verweis" / "innen", "Verknüpfung"),
                         (Path("relativ"), "vollständiger Pfad"),
                         (p / ".." / "nas", "vollständiger Pfad"),
                         (agent.MANDATE_DIR / "nas", "Fallordner")):
        monkeypatch.setenv("FEE_BACKUP_EXTERN", str(falsch))
        assert text in _ziel_einrichten(client), falsch
    monkeypatch.setenv("FEE_BACKUP_EXTERN", str(p))
    assert _ziel_einrichten(client) == ""
    marke = p / ".fee-agent-ziel"
    inhalt = marke.read_text()
    assert inhalt == db.autosicherung()["ziel_id"] and len(inhalt) == 32
    assert marke.stat().st_mode & 0o777 == 0o600
    assert _ziel_einrichten(client) == "" and marke.read_text() == inhalt  # wiederholbar
    # Eine fremde Kennung wird nie übernommen oder überschrieben
    marke.write_text("fremd")
    assert "schon eine Kennung" in _ziel_einrichten(client) and marke.read_text() == "fremd"


def test_kein_rest_wenn_die_kennung_nicht_gespeichert_wird(client, fall, ziel, monkeypatch):
    import feeagent.db as db

    def kaputt(f):
        raise sqlite3.OperationalError("locked")
    monkeypatch.setattr(db, "autosicherung_aendern", kaputt)
    assert _ziel_einrichten(client) and list(ziel.iterdir()) == []


@pytest.mark.parametrize("stoerung", ["fehlt", "falsch", "verweis", "ordner weg", "gleiches Geraet",
                                      "Variable fehlt"])
def test_lauf_ohne_gueltiges_ziel_schreibt_nirgends(client, auto_ohne_gpg, monkeypatch, tmp_path,
                                                    stoerung):
    from feeagent import sicherung, sicherungsziel
    ziel, marke = auto_ohne_gpg, auto_ohne_gpg / ".fee-agent-ziel"
    monkeypatch.setattr(sicherung, "bauen", lambda *a, **k: pytest.fail("zu früh"))
    if stoerung == "fehlt":
        marke.unlink()
    elif stoerung == "falsch":
        marke.write_text("0" * 32)
    elif stoerung == "verweis":
        marke.rename(tmp_path / "marke")
        marke.symlink_to(tmp_path / "marke")
    elif stoerung == "ordner weg":
        ziel.rename(tmp_path / "woanders")
    elif stoerung == "gleiches Geraet":
        monkeypatch.setattr(sicherungsziel, "_geraete", lambda m: {os.stat(tmp_path).st_dev})
    else:
        monkeypatch.delenv("FEE_BACKUP_EXTERN")
    r = _sichern()
    assert r["status"] == "fehler" and r["fehler"] and r["datei"] == ""
    assert not list(tmp_path.rglob("fee-auto-*")) and _arbeit_leer()
    ordner = sicherung.sicherungsordner()
    assert not ordner.exists() or not list(ordner.iterdir())  # kein lokaler Ersatz


def test_neue_geraetenummer_nach_dem_einhaengen_ist_erlaubt(client, auto_ohne_gpg, tmp_path):
    """Nur die Kennung zählt: Das Ziel kann nach einem Neustart ein neues Gerät sein."""
    ziel = auto_ohne_gpg
    kopie = tmp_path / "kopie"
    shutil.copytree(ziel, kopie)
    ziel.rename(tmp_path / "alt")
    kopie.rename(ziel)
    assert _sichern()["status"] == "ok"


def test_ziel_verschwindet_waehrend_des_laufs(client, auto_ohne_gpg, tmp_path, monkeypatch):
    """Der Deskriptor bleibt am alten Ziel: Im leeren Einhängepunkt landet nichts."""
    from feeagent import sicherung
    ziel, echt = auto_ohne_gpg, sicherung.bauen

    def bauen(*a, **k):
        ziel.rename(tmp_path / "ausgehaengt")
        ziel.mkdir()
        return echt(*a, **k)
    monkeypatch.setattr(sicherung, "bauen", bauen)
    _sichern()
    assert list(ziel.iterdir()) == []


@pytest.mark.parametrize("wann", ["schreiben", "pruefen", "umbenennen", "voll"])
def test_unterbrochene_kopie(client, auto_ohne_gpg, monkeypatch, wann):
    from feeagent import sicherungsziel
    Ziel = sicherungsziel.Ziel
    if wann == "schreiben":
        monkeypatch.setattr(os, "fsync", lambda fd: (_ for _ in ()).throw(OSError(errno.EIO, "x")))
    elif wann == "pruefen":
        echt = Ziel.summe
        monkeypatch.setattr(Ziel, "summe", lambda self, name: ("0" * 64, 1, 1)
                            if name.endswith(".part") else echt(self, name))
    elif wann == "umbenennen":
        monkeypatch.setattr(Ziel, "_umbenennen", lambda *a: (_ for _ in ()).throw(
            OSError(errno.EIO, "x")))
    else:
        monkeypatch.setattr(os, "fstatvfs", lambda fd: os.statvfs_result(
            (4096, 4096, 100, 1, 1, 9, 9, 9, 0, 255)))
    r = _sichern()
    assert r["status"] == "fehler" and r["datei"] and _auf_ziel(auto_ohne_gpg) == []
    monkeypatch.undo()


def test_absturz_vor_und_nach_dem_umbenennen(client, auto_ohne_gpg):
    """Reste werden nur über die Namen in der Datenbank geklärt."""
    import feeagent.db as db
    ziel = auto_ohne_gpg
    kennung = db.autosicherung()["ziel_id"]
    fertig, halb = b"vollstaendig", b"halb"
    for name, sha in (("fee-auto-1.zip.gpg", hashlib.sha256(fertig).hexdigest()),
                      ("fee-auto-2.zip.gpg", "0" * 64)):
        rid = db.sicherung_neu("zeitplan", kennung, "F")
        db.sicherung_setzen(rid, datei=name, sha256=sha)
    (ziel / "fee-auto-1.zip.gpg").write_bytes(fertig)
    (ziel / ".fee-auto-2.zip.gpg.part").write_bytes(halb)
    (ziel / ".fremd.part").write_bytes(halb)
    assert _sichern()["status"] == "ok"
    zwei, eins = db.sicherungen()[1:]
    assert eins["status"] == "ok" and eins["fehler"] == "Nachträglich bestätigt"
    assert zwei["status"] == "fehler" and zwei["geloescht_am"]
    assert (ziel / "fee-auto-1.zip.gpg").exists() and (ziel / ".fremd.part").exists()
    assert not (ziel / ".fee-auto-2.zip.gpg.part").exists()


@pytest.mark.parametrize("renameat2", [True, False])
def test_umbenennen_ersetzt_nie(client, auto_ohne_gpg, monkeypatch, renameat2):
    from feeagent import agent, sicherungsziel
    ziel = auto_ohne_gpg
    (ziel / "neu").write_text("vorhanden")
    (ziel / "alt").write_text("andere")

    class Ohne:
        def __init__(self, *a, **k):
            pass
    if not renameat2:  # wie bei NFS: nur link()
        monkeypatch.setattr(sicherungsziel.ctypes, "CDLL", Ohne)
    with sicherungsziel.ziel_oeffnen(agent.MANDATE_DIR) as z:
        with pytest.raises(FileExistsError):
            z._umbenennen("alt", "neu")
        assert (ziel / "neu").read_text() == "vorhanden"
        z._umbenennen("alt", "frei")
        assert (ziel / "frei").read_text() == "andere" and not (ziel / "alt").exists()
        if not renameat2:
            def nein(*a, **k):
                raise OSError(errno.EPERM, "x")
            monkeypatch.setattr(os, "link", nein)
            with pytest.raises(sicherungsziel.SicherungsFehler, match="sicher"):
                z._umbenennen("frei", "woanders")
            assert (ziel / "frei").exists() and not (ziel / "woanders").exists()


@pytest.mark.parametrize("fehler,erlaubt", [(errno.EINVAL, True), (errno.EOPNOTSUPP, True),
                                            (errno.EIO, False), (errno.ENOSPC, False)])
def test_ordner_fsync_nur_wenn_nicht_unterstuetzt(client, auto_ohne_gpg, monkeypatch, fehler,
                                                  erlaubt):
    import stat
    echt = os.fsync

    def fsync(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError(fehler, "x")
        echt(fd)
    monkeypatch.setattr(os, "fsync", fsync)
    assert (_sichern()["status"] == "ok") is erlaubt


def test_einrichtung_im_lauf_geaendert(client, auto_ohne_gpg, monkeypatch):
    from feeagent import sicherung
    echt = sicherung.bauen

    def bauen(*a, **k):
        assert client.put("/api/sicherung/aktiv", json={"aktiv": False}).status_code == 200
        return echt(*a, **k)
    monkeypatch.setattr(sicherung, "bauen", bauen)
    assert "geändert" in _sichern()["fehler"] and _auf_ziel(auto_ohne_gpg) == []


def test_haengendes_nas_blockiert_nur_den_hintergrund(client, auto_ohne_gpg, fall, monkeypatch):
    from feeagent import sicherungsziel
    haengt, weiter = threading.Event(), threading.Event()
    Ziel = sicherungsziel.Ziel
    echt = Ziel.marke_pruefen

    def marke(self, ziel_id):
        haengt.set()
        assert weiter.wait(20)
        return echt(self, ziel_id)
    monkeypatch.setattr(Ziel, "marke_pruefen", marke)
    try:
        assert client.post("/api/sicherung/jetzt").status_code == 202
        assert haengt.wait(10)
        start = time.monotonic()
        s = client.get("/api/sicherung/status").json()
        assert s["laeufe"][0]["status"] == "laeuft"
        assert client.post("/api/sicherung/jetzt").status_code == 409
        assert client.post("/api/sicherung/ziel").status_code == 409
        assert client.post("/api/sicherung").status_code == 200  # von Hand geht weiter
        name = client.delete("/api/mandates/geheimfall").json()["archiv"].rsplit("/", 1)[1]
        assert client.request("DELETE", f"/api/archiv/{name}", json={
            "bestaetigung": "geheimfall", "grund": "test"}).status_code == 200
        assert time.monotonic() - start < 10
    finally:
        weiter.set()
        _warten()


# ---------------------------------------------------------------- Ganzer Ablauf

@brauchtgpg
def test_sichern_entschluesseln_und_pruefen(client, auto, keys, tmp_path):
    """Erst der private Wegwerfschlüssel im Test macht die Sicherung wieder lesbar."""
    import feeagent.db as db
    vorher = {t: list(db.conn().execute(f"SELECT * FROM {t}")) for t in ("memory", "users")}
    assert client.post("/api/sicherung/jetzt").status_code == 202
    _warten()
    r = db.sicherungen()[0]
    assert (r["status"], r["fehler"], r["art"], r["schluessel"]) == ("ok", "", "sofort", keys["fpr"])
    assert _auf_ziel(auto) == [r["datei"]] and re.fullmatch(
        r"fee-auto-\d{8}-\d{6}-[0-9a-f]{16}\.zip\.gpg", r["datei"])
    datei = auto / r["datei"]
    assert datei.stat().st_mode & 0o777 == 0o600 and datei.stat().st_size == r["bytes"]
    assert hashlib.sha256(datei.read_bytes()).hexdigest() == r["sha256"]
    for p in auto.iterdir():  # auf dem Ziel ist nichts lesbar
        roh = p.read_bytes()
        assert GEHEIM.encode() not in roh and b"geheimfall" not in roh and b"PK\x03\x04" not in roh
    assert _arbeit_leer()
    assert {t: list(db.conn().execute(f"SELECT * FROM {t}")) for t in vorher} == vorher

    klar = tmp_path / "klar.zip"
    assert _gpg(keys["home"], "--output", str(klar), "--decrypt", str(datei)).returncode == 0
    with zipfile.ZipFile(klar) as z:
        assert z.read("mandate/geheimfall/dokumente/brief.txt").decode() == GEHEIM
    aus = subprocess.run([sys.executable, "-m", "feeagent.sicherung", "--pruefen", str(klar)],
                         cwd=REPO, capture_output=True, text=True, timeout=60)
    assert aus.returncode == 0 and "Prüfung bestanden" in aus.stdout, aus.stderr
    # Ohne den privaten Schlüssel geht es nicht
    leer = tmp_path / "leer"
    leer.mkdir(mode=0o700)
    try:
        assert _gpg(leer, "--decrypt", str(datei)).returncode != 0
    finally:
        subprocess.run(["gpgconf", "--homedir", str(leer), "--kill", "all"], capture_output=True)


@brauchtgpg
def test_keine_geheimnisse_in_settings_export_und_protokoll(client, auto, keys):
    import feeagent.db as db
    assert _sichern()["status"] == "ok"
    cfg = db.autosicherung()
    texte = {w: client.get(w).text for w in ("/api/settings", "/api/export", "/api/audit")}
    for weg, text in texte.items():
        assert cfg["ziel_id"] not in text and "BEGIN PGP" not in text, weg
        assert str(auto) not in text and '"autosicherung"' not in text, weg
    assert "sicherungen" not in client.get("/api/export").json()["daten"]
    assert keys["fpr"] not in texte["/api/settings"]
    protokoll = [a for a in client.get("/api/audit").json() if a["aktion"].startswith("autos")]
    assert [a["aktion"] for a in reversed(protokoll)] == [
        "autosicherung-schluessel", "autosicherung-code-erzeugt", "autosicherung-code-ok",
        "autosicherung-ziel", "autosicherung-ein", "autosicherung-erfolg"]
    assert "geheimfall" not in str(protokoll) + client.get("/api/sicherung/status").text
    assert "BEGIN PGP" not in client.get("/api/sicherung/status").text


def test_alles_nur_fuer_admins(client):
    from conftest import konto
    from feeagent import server
    konto("anna")
    anna = TestClient(server.app, client=("10.0.0.95", 5))
    anna.post("/api/login", json={"username": "anna", "password": "test"})
    gast = TestClient(server.app, client=("10.0.0.96", 5))
    wege = [("GET", "status", None), ("POST", "schluessel/pruefen", {"text": "x"}),
            ("PUT", "schluessel", {"text": "x", "fingerabdruck": "x", "verglichen": True}),
            ("POST", "code", None), ("POST", "code/pruefen", {"code": "x"}),
            ("POST", "ziel", None), ("PUT", "aktiv", {"aktiv": True}), ("POST", "jetzt", None)]
    for c, code in ((anna, 403), (gast, 401)):
        for methode, weg, daten in wege:
            assert c.request(methode, f"/api/sicherung/{weg}", json=daten).status_code == code, weg
    alle = {p for p in server.app.openapi()["paths"] if p.startswith("/api/sicherung/")}
    assert alle == {f"/api/sicherung/{w}" for _, w, _ in wege}


# ---------------------------------------------------------------- Zeitplan

def test_kein_zeitplan_beim_import():
    aus = subprocess.run(
        [sys.executable, "-c", "import threading, feeagent.server, feeagent.autosicherung\n"
                               "print([t.name for t in threading.enumerate()])"],
        cwd=REPO, capture_output=True, text=True, check=True, env=dict(os.environ)).stdout
    assert "MainThread" in aus and "sicherung" not in aus
    quelle = (REPO / "feeagent" / "server.py").read_text()
    assert quelle.count("autosicherung.starten()") == 1
    assert quelle.index("def main()") < quelle.index("autosicherung.starten()")


def _eintragen_lauf(status, alter, jetzt=None):
    import feeagent.db as db
    rid = db.sicherung_neu("zeitplan", "z", "F")
    zeit = int((jetzt or time.time()) - alter)
    db.sicherung_setzen(rid, status=status, gestartet=zeit, beendet=zeit)
    return rid


@pytest.mark.parametrize("laeufe,erwartet", [
    ([], True),
    ([("ok", 23 * 3600)], False), ([("ok", 25 * 3600)], True),
    ([("ok", 9 * TAG)], True),  # nach langer Pause nachholen
    ([("ok", 25 * 3600), ("fehler", 1800)], False),  # nach einem Fehler eine Stunde warten
    ([("ok", 25 * 3600), ("fehler", 3700)], True),
    ([("ok", 3600), ("fehler", 3700)], False),
    ([("ok", -30 * TAG)], True),  # Erfolg in der Zukunft: Uhr war verstellt
    ([("ok", 25 * 3600), ("fehler", -TAG)], True),
])
def test_faellig_nachholen_und_warten(client, laeufe, erwartet):
    import feeagent.db as db
    from feeagent import autosicherung
    for status, alter in laeufe:
        _eintragen_lauf(status, alter)
    assert autosicherung.faellig() is False  # ausgeschaltet
    db.autosicherung_aendern(lambda cfg: cfg.update(aktiv=True, ziel_id="z", fingerabdruck="F"))
    assert autosicherung.faellig() is erwartet


def test_takt_laeuft_nie_doppelt(client, auto_ohne_gpg):
    import feeagent.db as db
    from feeagent import autosicherung
    with autosicherung.lauf_sperre:
        assert autosicherung.pruefen() is False
    assert autosicherung.pruefen() is True
    assert autosicherung.pruefen() is False  # erst in 24 Stunden wieder
    assert [r["art"] for r in db.sicherungen()] == ["zeitplan"]


def test_schleife_ueberlebt_fehler_und_klaert_alte_laeufe(client, monkeypatch, capsys):
    import feeagent.db as db
    from feeagent import autosicherung

    class Ende(BaseException):
        pass
    takte = []

    def pruefen():
        raise sqlite3.OperationalError("geheimfall locked")

    def schlafen(s):
        takte.append(s)
        if len(takte) == 2:
            raise Ende
    db.sicherung_neu("zeitplan", "z", "F")
    monkeypatch.setattr(autosicherung, "pruefen", pruefen)
    monkeypatch.setattr(autosicherung.time, "sleep", schlafen)
    with pytest.raises(Ende):
        autosicherung._schleife()
    assert takte == [900, 900]
    r = db.sicherungen()[0]
    assert r["status"] == "fehler" and "Unterbrochen" in r["fehler"] and r["beendet"]
    fehler = capsys.readouterr().err
    assert fehler.count("OperationalError") == 2 and "geheimfall" not in fehler


def test_datenbank_nicht_erreichbar_steht_in_stderr(client, auto_ohne_gpg, monkeypatch, capsys):
    import feeagent.db as db

    def kaputt(*a, **k):
        raise sqlite3.OperationalError("geheimfall")
    monkeypatch.setattr(db, "sicherung_setzen", kaputt)
    _sichern()
    fehler = capsys.readouterr().err
    assert fehler.count("OperationalError") == 2 and "geheimfall" not in fehler
    assert _auf_ziel(auto_ohne_gpg) == []  # ohne Eintrag wird nichts kopiert


def test_nur_der_erste_fehler_einer_reihe_im_protokoll(client, auto_ohne_gpg, capsys):
    marke = auto_ohne_gpg / ".fee-agent-ziel"
    inhalt = marke.read_text()

    def aktionen():
        return [a["aktion"] for a in reversed(client.get("/api/audit").json())
                if a["aktion"] in ("autosicherung-erfolg", "autosicherung-fehler")]
    marke.write_text("falsch")
    for _ in range(3):
        _sichern()
    marke.write_text(inhalt)
    _sichern()
    marke.write_text("falsch")
    _sichern()
    assert aktionen() == ["autosicherung-fehler", "autosicherung-erfolg", "autosicherung-fehler"]
    assert capsys.readouterr().err.count("Kennung") == 4


# ---------------------------------------------------------------- Aufbewahrung

def _bestand(ziel, abstaende, jetzt=None):
    """Gute Sicherungen mit Dateien; abstaende in Stunden, älteste zuerst."""
    import feeagent.db as db
    kennung, zeit = db.autosicherung()["ziel_id"], int(jetzt or time.time())
    zeit -= sum(abstaende) * 3600
    namen = []
    for i, stunden in enumerate(abstaende):
        inhalt = f"Sicherung {i}".encode()
        name = f"fee-auto-{i}.zip.gpg"
        (ziel / name).write_bytes(inhalt)
        rid = db.sicherung_neu("zeitplan", kennung, "F")
        db.sicherung_setzen(rid, status="ok", datei=name, gestartet=zeit, beendet=zeit,
                            sha256=hashlib.sha256(inhalt).hexdigest())
        namen.append(name)
        zeit += stunden * 3600
    return namen


def _uebrig(ziel, namen):
    return [n for n in namen if (ziel / n).exists()]


def test_aufbewahrung_dreissig_tage(client, auto_ohne_gpg):
    import feeagent.db as db
    ziel = auto_ohne_gpg
    namen = _bestand(ziel, [24] * 34 + [12])  # 34,5 bis 0,5 Tage alt
    (ziel / "fee-20200101-000000-abcd.zip.gpg").write_text("von Hand")
    (ziel / "fee-auto-unbekannt.zip.gpg").write_text("unbekannt")
    (ziel / "urlaub.jpg").write_text("privat")
    for p in ziel.iterdir():
        os.utime(p, (1, 1))  # das Dateialter spielt keine Rolle
    neu = _sichern()
    assert neu["status"] == "ok"
    weg = [n for n in namen if n not in _uebrig(ziel, namen)]
    assert weg == namen[:5]  # 34,5 bis 30,5 Tage alt; 29,5 Tage bleibt
    assert {"fee-20200101-000000-abcd.zip.gpg", "fee-auto-unbekannt.zip.gpg", "urlaub.jpg",
            ".fee-agent-ziel", neu["datei"]} <= {p.name for p in ziel.iterdir()}
    assert [r["datei"] for r in db.sicherungen() if r["geloescht_am"]] == weg[::-1]
    s = client.get("/api/sicherung/status").json()
    assert (s["aufraeumen"], s["unbekannt"]) == ("", 1)


def test_aufbewahrung_nur_nach_erfolg_und_mindestens_drei(client, auto_ohne_gpg, monkeypatch):
    from feeagent import autosicherung
    ziel = auto_ohne_gpg
    namen = _bestand(ziel, [24] * 35)
    marke = (ziel / ".fee-agent-ziel").read_text()
    (ziel / ".fee-agent-ziel").write_text("falsch")
    assert _sichern()["status"] == "fehler" and _uebrig(ziel, namen) == namen
    (ziel / ".fee-agent-ziel").write_text(marke)
    monkeypatch.setattr(autosicherung, "AUFBEWAHREN_TAGE", 0)
    assert _sichern()["status"] == "ok"
    assert _uebrig(ziel, namen) == namen[-2:]  # mit der neuen sind es drei


@pytest.mark.parametrize("stelle", [-1, -2])
@pytest.mark.parametrize("schaden", ["beschaedigt", "fehlt"])
def test_beschaedigte_neueste_verhindert_jedes_loeschen(client, auto_ohne_gpg, schaden, stelle):
    ziel = auto_ohne_gpg
    namen = _bestand(ziel, [24] * 35)
    if schaden == "fehlt":
        (ziel / namen[stelle]).unlink()
    else:
        (ziel / namen[stelle]).write_bytes(b"anders")
    vorher = _uebrig(ziel, namen)
    assert _sichern()["status"] == "ok"  # die neue Sicherung selbst ist gut
    assert _uebrig(ziel, namen) == vorher
    assert "nichts gelöscht" in client.get("/api/sicherung/status").json()["aufraeumen"]


def test_veraenderte_fehlende_oder_verlinkte_alte_datei(client, auto_ohne_gpg, tmp_path):
    import feeagent.db as db
    ziel = auto_ohne_gpg
    namen = _bestand(ziel, [24] * 36)
    (ziel / namen[0]).write_bytes(b"veraendert")
    (ziel / namen[1]).unlink()
    (tmp_path / "echt").write_bytes((ziel / namen[2]).read_bytes())
    (ziel / namen[2]).unlink()
    (ziel / namen[2]).symlink_to(tmp_path / "echt")
    assert _sichern()["status"] == "ok"
    assert (ziel / namen[0]).read_bytes() == b"veraendert"
    assert (ziel / namen[2]).is_symlink() and (tmp_path / "echt").exists()
    assert not (ziel / namen[3]).exists()  # unveränderte werden trotzdem gelöscht
    eintrag = {r["datei"]: r for r in db.sicherungen()}
    assert not eintrag[namen[0]]["geloescht_am"] and not eintrag[namen[2]]["geloescht_am"]
    assert eintrag[namen[1]]["fehler"] == "Fehlte schon auf dem Ziel"
    assert "nicht gelöscht" in client.get("/api/sicherung/status").json()["aufraeumen"] \
        or "fehlte" in client.get("/api/sicherung/status").json()["aufraeumen"]


def test_anderes_ziel_bleibt_unberuehrt(client, auto_ohne_gpg):
    import feeagent.db as db
    ziel = auto_ohne_gpg
    namen = _bestand(ziel, [24] * 35)
    with db.conn() as c:
        c.execute("UPDATE sicherungen SET ziel_id='anderes'")
    assert _sichern()["status"] == "ok" and _uebrig(ziel, namen) == namen


def test_aufraeumfehler_macht_gute_sicherung_nicht_schlecht(client, auto_ohne_gpg, monkeypatch):
    from feeagent import autosicherung
    monkeypatch.setattr(autosicherung, "_aufbewahren", lambda *a: (_ for _ in ()).throw(
        OSError(errno.EIO, "x", "/pfad/geheimfall")))
    assert _sichern()["status"] == "ok"
    s = client.get("/api/sicherung/status").json()
    assert "Aufräumen fehlgeschlagen" in s["aufraeumen"] and "geheimfall" not in str(s)
    monkeypatch.undo()


@pytest.mark.parametrize("sprung", [100 * 365 * TAG, 40 * TAG, 4 * TAG, -40 * TAG])
def test_uhrensprung_loescht_keine_guten_sicherungen(client, auto_ohne_gpg, monkeypatch, sprung):
    from feeagent import autosicherung
    ziel, echt = auto_ohne_gpg, time.time
    namen = _bestand(ziel, [24] * 20)  # alle jünger als 30 Tage
    monkeypatch.setattr(autosicherung.time, "time", lambda: echt() + sprung)
    for _ in range(3):
        assert _sichern()["status"] == "ok"
    monkeypatch.setattr(autosicherung.time, "time", echt)
    for _ in range(3):  # Uhr wieder richtig
        assert _sichern()["status"] == "ok"
    assert _uebrig(ziel, namen) == namen


def test_alter_zaehlt_nur_plausible_abstaende():
    from feeagent.autosicherung import _alter

    def alter(*abstaende):  # älteste zuerst, in Stunden
        zeit, reihe = 0, [{"id": 0, "gestartet": 0}]
        for i, a in enumerate(abstaende, 1):
            zeit += a * 3600
            reihe.append({"id": i, "gestartet": zeit})
        return _alter(reihe[::-1])[0] / 3600
    assert alter(24, 24, 24) == 72
    assert alter(24, 65, 24) == 113  # ein Wochenende zählt mit
    assert alter(24, 73, 24) == 48  # eine längere Lücke nicht
    assert alter(24, 999_999, -999_999, 24) == 48
    assert _alter([]) == {}


# ---------------------------------------------------------------- Gelöschte Fälle

def _fall_loeschen(client, slug="geheimfall"):
    name = client.delete(f"/api/mandates/{slug}").json()["archiv"].rsplit("/", 1)[1]
    assert client.request("DELETE", f"/api/archiv/{name}", json={
        "bestaetigung": slug, "grund": "test"}).status_code == 200


def test_loeschhinweis_ohne_namen(client, auto_ohne_gpg, monkeypatch):
    import feeagent.db as db

    def offen():
        return client.get("/api/sicherung/status").json()["loeschung_offen"]
    client.post("/api/mandates", json={"slug": "bleibt", "anzeigename": "B"})
    alt = _sichern()
    assert offen() == 0 and db.letzte_loeschung() is None
    # Auch wenn die Uhr beim Löschen falsch ging, zählt die Reihenfolge
    with db.conn() as c:
        c.execute("UPDATE sicherungen SET gestartet=gestartet+99999999")
    _fall_loeschen(client)
    assert set(db.letzte_loeschung()) == {"zeit", "bis_id"} and offen() == 1
    assert "geheimfall" not in json.dumps(db.get_settings({}))
    assert _sichern()["status"] == "ok" and offen() == 1  # spätere enthalten den Fall nicht
    db.sicherung_setzen(alt["id"], geloescht_am=1)
    assert offen() == 0
    # Ein noch laufender und ein unterbrochener Lauf können den Fall enthalten
    laufend = db.sicherung_neu("zeitplan", "z", "F")
    _fall_loeschen(client, "bleibt")
    assert offen() == 2
    db.sicherungen_unterbrochen()
    assert offen() == 1
    db.sicherung_setzen(laufend, datei="fee-auto-x.zip.gpg")
    assert offen() == 2


# ---------------------------------------------------------------- Status und Oberfläche

@pytest.mark.parametrize("laeufe,cfg,warnung", [
    ([("ok", 3600)], {}, None),
    ([("ok", 47 * 3600)], {}, None), ([("ok", 49 * 3600)], {}, "48 Stunden"),
    ([("ok", 7200), ("fehler", 60)], {}, "fehlgeschlagen"),
    ([("fehler", 7200), ("ok", 60)], {}, None),
    ([], {"aktiv_seit": -3600}, None), ([], {"aktiv_seit": -49 * 3600}, "48 Stunden"),
    ([("ok", -5 * TAG)], {}, "Zukunft"),
    ([("ok", 60)], {"ablauf": 20 * TAG}, "läuft bald ab"),
    ([("ok", 60)], {"ablauf": 40 * TAG}, None),
])
def test_warnungen(client, laeufe, cfg, warnung):
    import feeagent.db as db
    for status, alter in laeufe:
        _eintragen_lauf(status, alter)
    jetzt = int(time.time())
    db.autosicherung_aendern(lambda c: c.update({k: jetzt + v for k, v in cfg.items()}))

    def warnungen():
        return client.get("/api/sicherung/status").json()["warnungen"]
    assert warnungen() == []  # ausgeschaltet: nur ein ruhiger Hinweis in der Verwaltung
    db.autosicherung_aendern(lambda c: c.update(aktiv=True, ziel_id="z", fingerabdruck="F"))
    assert len(warnungen()) == bool(warnung) and (not warnung or warnung in warnungen()[0])


def test_status_beruehrt_nie_das_ziel(client, auto_ohne_gpg, monkeypatch):
    from feeagent import autosicherung, sicherungsziel
    monkeypatch.setattr(autosicherung, "ziel_oeffnen", lambda *a: pytest.fail("Zugriff"))
    monkeypatch.setattr(sicherungsziel.Ziel, "summe", lambda *a: pytest.fail("Zugriff"))
    shutil.rmtree(auto_ohne_gpg)
    assert client.get("/api/sicherung/status").status_code == 200
    assert client.put("/api/sicherung/aktiv", json={"aktiv": False}).status_code == 200


def test_datenbank_ohne_sicherungen_wird_erweitert(client):
    import feeagent.db as db
    with db.conn() as c:
        c.execute("DROP TABLE sicherungen")
    db._bereit.discard(db.DB_PATH)
    s = client.get("/api/sicherung/status").json()
    assert (s["aktiv"], s["laeufe"], s["loeschung_offen"]) == (False, [], 0)


def test_oberflaeche_verspricht_nur_geprueftes():
    v = (JS / "seiten" / "sicherung.js").read_text(encoding="utf-8")
    alles = "".join(p.read_text(encoding="utf-8") for p in JS.rglob("*.js"))
    assert "Wiederherstellung geprüft" not in alles
    assert "Nicht geprüft" in v and "private Schlüssel" in v
    assert "Löschung in Sicherungen noch offen" in v
    assert "type: 'checkbox', required: true" in v
    app = (JS / "app.js").read_text(encoding="utf-8")
    assert "istAdmin()" in app and "/api/sicherung/status" in app and "role: 'alert'" in app


def test_docker_bindet_nas_nur_auf_wunsch_ein():
    zeilen = (REPO / "docker-compose.yml").read_text(encoding="utf-8").splitlines()
    # Nur gelesen: der Zeitpunkt der letzten Gesamtsicherung für die Statusseite
    zeilen.remove("      FEE_GESAMTSICHERUNG: /geheimnisse/gesamtsicherung.json")
    betroffen = [z for z in zeilen if "FEE_BACKUP_EXTERN" in z or "sicherung" in z.lower()]
    assert all(z.strip().startswith("#") for z in betroffen)
    # Erst docker/lokal.sh bindet das Ziel ein, und nur mit FEE_SICHERUNG_ORDNER in .env
    lokal = (REPO / "docker/lokal.sh").read_text(encoding="utf-8")
    assert '[ -z "$sicherung" ] || echo "    environment: {FEE_BACKUP_EXTERN: /sicherung}"' in lokal
    assert "create_host_path: false" in lokal
    assert "gnupg" in (REPO / "Dockerfile").read_text(encoding="utf-8")


def test_automatik_ist_nur_in_der_kopie_aus(client, tmp_path):
    """Eine Probe-Wiederherstellung darf nie auf das echte Ziel schreiben."""
    import feeagent.autosicherung as autosicherung
    import feeagent.db as db
    import feeagent.sicherung as sicherung
    db.autosicherung_aendern(lambda cfg: cfg.update(aktiv=True, aktiv_seit=5, ziel_id="z"))
    kopie = tmp_path / "kopie.db"
    sicherung._db_kopie(kopie)
    assert db.autosicherung()["aktiv"] is True and autosicherung.faellig()
    with sqlite3.connect(kopie) as c:
        cfg = json.loads(c.execute(
            "SELECT value FROM settings WHERE key='autosicherung'").fetchone()[0])
    c.close()
    assert cfg["aktiv"] is False and cfg["aktiv_seit"] == 0 and cfg["ziel_id"] == "z"


# ---------------------------------------------------------------- Funde der Abschlussprüfung

@pytest.mark.parametrize("feld", ["ziel_id", "fingerabdruck"])
def test_alter_erfolg_zaehlt_nach_wechsel_nicht(client, auto_ohne_gpg, feld):
    """Nach einem Wechsel sofort sichern, nach einem Fehler dort stündlich wiederholen."""
    import feeagent.db as db
    from feeagent import autosicherung
    assert _sichern()["status"] == "ok" and autosicherung.faellig() is False
    db.autosicherung_aendern(lambda cfg: cfg.update(
        {feld: "NEU", "aktiv_seit": int(time.time()) - 49 * 3600}))
    assert autosicherung.faellig() is True
    s = client.get("/api/sicherung/status").json()
    assert s["letzter_erfolg"] == 0 and any("48 Stunden" in w for w in s["warnungen"])
    cfg = db.autosicherung()
    rid = db.sicherung_neu("zeitplan", cfg["ziel_id"], cfg["fingerabdruck"])
    db.sicherung_setzen(rid, status="fehler", beendet=int(time.time()) - 3700)
    assert autosicherung.faellig() is True
    db.sicherung_setzen(rid, beendet=int(time.time()))
    assert autosicherung.faellig() is False


def test_nachtraeglich_bestaetigte_sicherung_gilt_nicht_als_frisch(client, auto_ohne_gpg, monkeypatch):
    import feeagent.db as db
    from feeagent import autosicherung
    inhalt, start = b"vollstaendig", int(time.time()) - 5 * TAG
    rid = db.sicherung_neu("zeitplan", db.autosicherung()["ziel_id"], "F")
    db.sicherung_setzen(rid, datei="fee-auto-1.zip.gpg", gestartet=start,
                        sha256=hashlib.sha256(inhalt).hexdigest())
    (auto_ohne_gpg / "fee-auto-1.zip.gpg").write_bytes(inhalt)
    monkeypatch.setattr(autosicherung, "_sichern", lambda *a: (_ for _ in ()).throw(
        OSError(errno.ENOSPC, "x")))
    assert _sichern()["status"] == "fehler"
    s = client.get("/api/sicherung/status").json()
    assert s["letzter_erfolg"] == start and any("48 Stunden" in w for w in s["warnungen"])
    db.sicherung_setzen(db.sicherungen()[0]["id"], beendet=int(time.time()) - 3700)
    assert autosicherung.faellig() is True


def test_unlesbare_altdatei_verhindert_keine_neue_sicherung(client, auto_ohne_gpg, monkeypatch):
    import feeagent.db as db
    from feeagent.sicherungsziel import Ziel
    rid = db.sicherung_neu("zeitplan", db.autosicherung()["ziel_id"], "F")
    db.sicherung_setzen(rid, datei="fee-auto-1.zip.gpg", sha256="0" * 64)
    (auto_ohne_gpg / "fee-auto-1.zip.gpg").write_bytes(b"x")
    echt = Ziel.summe

    def summe(self, name):
        if name == "fee-auto-1.zip.gpg":
            raise OSError(errno.EIO, "x")
        return echt(self, name)
    monkeypatch.setattr(Ziel, "summe", summe)
    assert _sichern()["status"] == "ok"
    alt = next(r for r in db.sicherungen() if r["id"] == rid)
    assert alt["status"] == "fehler" and not alt["geloescht_am"]
    warnungen = client.get("/api/sicherung/status").json()["warnungen"]
    assert any(f"#{rid} ist nicht prüfbar" in w for w in warnungen)


def test_fehlende_fallordner_warnen_und_stoppen_das_loeschen(client, auto_ohne_gpg):
    """Nicht eingehängter Datenträger: Fremde Ordner täuschen keine vollständige Sicherung vor."""
    import feeagent.db as db
    from feeagent import agent
    namen = _bestand(auto_ohne_gpg, [24] * 34 + [12])
    assert client.post("/api/mandates", json={"slug": "weg", "anzeigename": "W"}).status_code == 200
    ordner = agent.mandate_path("weg")
    beiseite = ordner.parent.parent / "beiseite"
    ordner.rename(beiseite)
    (agent.MANDATE_DIR / ".Trash-1000").mkdir()
    assert _sichern()["status"] == "ok"
    assert _uebrig(auto_ohne_gpg, namen) == namen
    warnungen = client.get("/api/sicherung/status").json()["warnungen"]
    assert any("Anzahl: 1" in w and "weg" not in w for w in warnungen)
    # Archivierte Fälle gelten als vorhanden
    (agent.MANDATE_DIR / "_archiv").mkdir(exist_ok=True)
    beiseite.rename(agent.MANDATE_DIR / "_archiv" / "weg-1700000000")
    assert _sichern()["status"] == "ok" and db.alle_meta().get("weg") is not None
    assert len(_uebrig(auto_ohne_gpg, namen)) < len(namen)
    assert client.get("/api/sicherung/status").json()["warnungen"] == []
