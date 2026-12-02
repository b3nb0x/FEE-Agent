"""Gesamtsicherung, Wiederherstellung, Statusseite und Funktionsprüfung ohne laufendes Docker.

Docker selbst ersetzt in den Skripttests ein kleines Programm, das alle Aufrufe aufschreibt.
"""
import hashlib
import io
import json
import os
import shutil
import signal
import socket
import sqlite3
import stat
import subprocess
import tempfile
import sys
import tarfile
import threading
import time
from contextlib import closing, contextmanager
from pathlib import Path

import pytest
from test_sicherung import _gpg, brauchtgpg, keys  # noqa: F401 – Wegwerfschlüssel

from feeagent import gesamtsicherung as gs
from feeagent.sicherung import SicherungsFehler

REPO = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- Archive bauen

def _datei(p, inhalt="erfunden"):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(inhalt)
    p.chmod(0o600)


@contextmanager
def _db(p):
    """Speichert und schließt. sqlite3 selbst schließt mit „with“ nicht."""
    with closing(sqlite3.connect(p)) as c, c:
        yield c


def _fee_db(p, **einstellungen):
    from feeagent import schema
    p.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(p)
    schema.anlegen(c)
    with c:
        c.executemany("INSERT INTO settings VALUES(?,?)",
                      [(k, v if isinstance(v, str) else json.dumps(v))
                       for k, v in einstellungen.items()])
    c.close()


@pytest.fixture()
def quelle(tmp_path):
    q = tmp_path / "quelle"
    _fee_db(q / gs.FEE_DB, paperless={"aktiv": True, "zugang": "a" * 16, "angehalten": False},
            autosicherung={"aktiv": True, "aktiv_seit": 5})
    with _db(q / gs.FEE_DB) as c:
        c.execute("INSERT INTO ki_freigaben(mandate,endpoint,host,modell,text,nachweis,"
                  "erteilt_von,erteilt_am) VALUES('a','e','h','m','t','n','x','2026')")
        c.execute("INSERT INTO paperless_loeschungen(fee_id,zugang,task_id,paperless_id,gesendet,"
                  "erstellt,geloescht) VALUES('fee-1','z','',1,1,1,0),('fee-2','z','',2,1,1,9)")
    _datei(q / "paperless-daten/x.txt")
    with _db(q / gs.PAPERLESS_DB) as c:
        c.execute("CREATE TABLE documents_document(id)")
    for name in ("fee-daten/mandate/fall/eingang/brief.pdf",
                 "fee-daten/mandate/_archiv/kanzlei-rechnungen/eingang/r.pdf",
                 "fee-daten/mandate/_archiv/.geloescht-x/rest.pdf",
                 "fee-daten/config/sicherung-arbeit/lauf-1/klar.zip",
                 "paperless-dokumente/documents/a.pdf", "valkey-daten/dump.rdb", "env",
                 "geheimnisse/paperless/schluessel", "geheimnisse/fee-agent/paperless.json",
                 gs.STAND):
        _datei(q / name, name)
    (q / "valkey-daten").chmod(0o1777)
    (q / "fee-daten/mandate/verknuepfung").symlink_to("/etc/passwd")
    return q


def _archiv(quelle):
    f = io.BytesIO()
    gs.schreiben(quelle, f, {"version": "test", "abbilder": []})
    return f.getvalue()


def _eintraege(daten):
    with tarfile.open(fileobj=io.BytesIO(daten)) as tar:
        return [(i, tar.extractfile(i).read() if i.isfile() else None) for i in tar]


def _umbauen(daten, aendern):
    """Einträge ändern und ein passendes Inhaltsverzeichnis schreiben."""
    eintraege = _eintraege(daten)
    manifest = json.loads(eintraege.pop()[1])
    eintraege = aendern(eintraege)
    manifest["eintraege"] = {i.name: gs._angaben(i, None if i.isdir() else
                                                 hashlib.sha256(b or b"").hexdigest())
                             for i, b in eintraege}
    roh = json.dumps(manifest).encode()
    info = tarfile.TarInfo(gs.MANIFEST)
    info.size = len(roh)
    f = io.BytesIO()
    with tarfile.open(fileobj=f, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for i, b in [*eintraege, (info, roh)]:
            tar.addfile(i, None if b is None else io.BytesIO(b))
    return f.getvalue()


def _info(name, art=tarfile.REGTYPE, modus=0o600, ziel=""):
    i = tarfile.TarInfo(name)
    i.type, i.mode, i.linkname = art, modus, ziel
    return i


def _pruefen(daten, tmp_path):
    return gs.pruefen(io.BytesIO(daten), tmp_path)


# ---------------------------------------------------------------- Schreiben und Prüfen

def test_inhalt_und_ausnahmen(quelle, tmp_path):
    _datei(quelle / f"{gs.FEE_DB}-shm")
    vorher = (quelle / gs.FEE_DB).read_bytes()
    daten = _archiv(quelle)
    namen = {i.name: i for i, _ in _eintraege(daten)}
    assert {"env", gs.FEE_DB, gs.PAPERLESS_DB, "geheimnisse/fee-agent/paperless.json",
            "fee-daten/mandate/_archiv/kanzlei-rechnungen/eingang/r.pdf",
            "valkey-daten/dump.rdb"} <= namen.keys()
    assert not [n for n in namen if n in gs.AUSGENOMMEN or "geloescht-" in n
                or "sicherung-arbeit" in n or "verknuepfung" in n]
    assert namen["valkey-daten"].mode == 0o1777  # so legt Valkey seinen Ordner an
    r = _pruefen(daten, tmp_path)
    assert r["version"] == "test"
    assert r["paperless"] and not list(tmp_path.glob("pruefung-*"))
    assert (quelle / gs.FEE_DB).read_bytes() == vorher  # das Original bleibt unverändert


def test_ohne_paperless_und_unvollstaendiges_paperless(quelle, tmp_path):
    shutil.rmtree(quelle / "valkey-daten")
    with pytest.raises(SicherungsFehler, match="fehlen Teile"):
        _pruefen(_archiv(quelle), tmp_path)
    shutil.rmtree(quelle / "paperless-daten")
    shutil.rmtree(quelle / "paperless-dokumente")
    assert _pruefen(_archiv(quelle), tmp_path)["paperless"] is False


def test_ungewoehnliche_namen_und_sonderdateien(quelle, tmp_path):
    name = os.fsdecode(b"fee-daten/mandate/fall/eingang/Uml\xe4ut\nneu.pdf")
    _datei(quelle / name)
    assert name in _pruefen(_archiv(quelle), tmp_path)["eintraege"]
    os.mkfifo(quelle / "fee-daten/mandate/pipe")
    with pytest.raises(SicherungsFehler, match="Sonderdatei"):
        _archiv(quelle)


@pytest.mark.parametrize("boese", [
    _info("fee-daten/..", tarfile.DIRTYPE), _info("fee-daten/../../boese"), _info("/etc/boese"), _info("fee-daten/x/../../y"),
    _info("fee-daten/x", tarfile.SYMTYPE, ziel="/etc/passwd"),
    _info("fee-daten/x", tarfile.LNKTYPE, ziel="env"), _info("fee-daten/x", tarfile.CHRTYPE),
    _info("fee-daten/x", tarfile.BLKTYPE), _info("fee-daten/x", tarfile.FIFOTYPE),
    _info("fee-daten/x", modus=0o4755), _info("fee-daten/x", tarfile.DIRTYPE, 0o4755),
    _info("fremd", tarfile.DIRTYPE), _info("env2"), _info("fehlt/x"), _info("env/x"),
    _info("fee-daten/mandate"), _info(gs.STAND), _info("fee-daten/nie-angelegt/x"),
], ids=lambda i: f"{i.name}-{i.type}-{i.mode:o}")
def test_boesartige_eintraege(quelle, tmp_path, boese):
    daten = _umbauen(_archiv(quelle), lambda e: [*e, (boese, b"" if boese.isreg() else None)])
    ziel = tmp_path / "ziel"
    ziel.mkdir()
    with pytest.raises(SicherungsFehler):
        gs.lesen(io.BytesIO(daten), lambda name: None)
    with pytest.raises(SicherungsFehler):
        gs.pruefen(io.BytesIO(daten), tmp_path, ziel)
    assert not (tmp_path / "boese").exists()


def test_beschaedigte_archive(quelle, tmp_path):
    daten = _archiv(quelle)
    eintraege = _eintraege(daten)

    def ohne_manifest():
        f = io.BytesIO()
        with tarfile.open(fileobj=f, mode="w") as tar:
            for i, b in eintraege[:-1]:
                tar.addfile(i, None if b is None else io.BytesIO(b))
        return f.getvalue()

    def anhaengen():
        f = io.BytesIO()
        with tarfile.open(fileobj=f, mode="w", format=tarfile.PAX_FORMAT) as tar:
            for i, b in [*eintraege, eintraege[-1]]:  # zweites, sonst gültiges Verzeichnis
                tar.addfile(i, None if b is None else io.BytesIO(b))
        return f.getvalue()

    i = daten.index(b"paperless-dokumente/documents/a.pdf", daten.index(b"documents/a.pdf") + 600)
    geaendert = daten[:i] + b"X" + daten[i + 1:]
    for schlecht in (b"", b"x" * 5000, daten[:len(daten) // 2], daten[:1024], geaendert,
                     ohne_manifest(), anhaengen()):
        with pytest.raises(SicherungsFehler):
            _pruefen(schlecht, tmp_path)
    assert not list(tmp_path.glob("pruefung-*"))


def test_kaputte_datenbank_wird_abgelehnt(quelle, tmp_path):
    for name in (gs.PAPERLESS_DB, gs.FEE_DB):
        gut = (quelle / name).read_bytes()
        (quelle / name).write_bytes(gut[:4096] + b"\xff" * (len(gut) - 4096) if name == gs.FEE_DB
                                    else b"keine Datenbank")
        with pytest.raises(SicherungsFehler, match="Datenbank von"):
            _pruefen(_archiv(quelle), tmp_path)
        (quelle / name).write_bytes(gut)


def test_wal_wird_mitgelesen(quelle, tmp_path):
    """Nach einem harten Ende stehen die letzten Änderungen nur in der WAL-Datei."""
    c = sqlite3.connect(quelle / gs.FEE_DB)
    c.execute("PRAGMA wal_autocheckpoint=0")
    with c:
        c.execute("INSERT INTO settings VALUES('nur-wal','1')")
    daten = _archiv(quelle)
    c.close()
    ziel = _volumes(tmp_path)
    _uebernehmen(daten, ziel, "ernstfall")
    with _db(ziel / gs.FEE_DB) as c:
        assert c.execute("SELECT value FROM settings WHERE key='nur-wal'").fetchone() == ("1",)


def test_kommandozeile_prueft_ohne_fastapi(quelle, tmp_path):
    datei = tmp_path / "archiv.tar"
    datei.write_bytes(_archiv(quelle))
    sperre = "import sys; sys.modules['fastapi'] = None; "
    for inhalt, code in ((datei.read_bytes(), 0), (datei.read_bytes()[:3000], 1)):
        datei.write_bytes(inhalt)
        r = subprocess.run([sys.executable, "-B", "-c", sperre + "from feeagent import "
                            "gesamtsicherung as g; sys.exit(g.main(sys.argv[1:]))", "pruefen",
                            str(datei)], cwd=REPO, capture_output=True, text=True)
        assert r.returncode == code, r.stderr
        assert ("Prüfung bestanden" in r.stdout) == (code == 0) and "Traceback" not in r.stderr


# ---------------------------------------------------------------- Wiederherstellen

def _volumes(tmp_path, teile=gs.VOLUMES):
    ziel = tmp_path / "ziel"
    for v in teile:
        (ziel / v).mkdir(parents=True)
    return ziel


def _uebernehmen(daten, ziel, modus):
    summe = gs.lesen(io.BytesIO(daten), lambda name: None)["summe"]
    gs.uebernehmen(io.BytesIO(daten), ziel, modus, summe, 1)


def test_wiederherstellen_bleibt_bis_zur_freigabe_gesperrt(quelle, tmp_path):
    ziel = _volumes(tmp_path)
    with pytest.raises(SicherungsFehler, match="nicht vollständig"):
        gs.freigeben(ziel)
    _uebernehmen(_archiv(quelle), ziel, "ernstfall")
    for v in gs.VOLUMES:
        assert (ziel / v / gs.MARKE).exists() and (ziel / v).stat().st_mode & 0o7777 == 0o700
    gs.freigeben(ziel)
    soll = {n: e for n, e in gs.lesen(io.BytesIO(_archiv(quelle)), lambda n: None)
            ["eintraege"].items() if n.split("/")[0] in gs.VOLUMES}
    ist = {str(p.relative_to(ziel)): p.stat() for p in ziel.rglob("*")}
    assert ist.keys() == soll.keys()
    for n, st in ist.items():
        assert (stat.S_IMODE(st.st_mode), st.st_uid, int(st.st_mtime)) == (
            soll[n]["modus"], soll[n]["uid"], soll[n]["zeit"]), n
    assert (ziel / "valkey-daten/dump.rdb").read_bytes() == (
        quelle / "valkey-daten/dump.rdb").read_bytes()


def test_fehler_beim_entpacken_laesst_gesperrte_volumes(quelle, tmp_path, monkeypatch):
    ziel = _volumes(tmp_path)

    def fehler(datenbank):
        raise OSError(28, "voll")
    monkeypatch.setattr(gs, "fee_anhalten", fehler)
    with pytest.raises(OSError):
        _uebernehmen(_archiv(quelle), ziel, "ernstfall")
    assert all((ziel / v).stat().st_mode & 0o7777 == 0o700 for v in gs.VOLUMES)
    with pytest.raises(SicherungsFehler):
        gs.freigeben(ziel)
    monkeypatch.undo()
    with pytest.raises(SicherungsFehler, match="schon Daten"):  # nie in halbe Daten
        _uebernehmen(_archiv(quelle), ziel, "ernstfall")


def test_nie_in_vorhandene_daten_und_nur_das_gepruefte_archiv(quelle, tmp_path):
    daten, ziel = _archiv(quelle), _volumes(tmp_path)
    with pytest.raises(SicherungsFehler, match="seit der Prüfung verändert"):
        gs.uebernehmen(io.BytesIO(daten), ziel, "ernstfall", "0" * 64, 1)
    shutil.rmtree(ziel)
    ziel = _volumes(tmp_path)
    _datei(ziel / "paperless-dokumente/alt.pdf", "alt")
    with pytest.raises(SicherungsFehler, match="schon Daten"):
        _uebernehmen(daten, ziel, "ernstfall")
    assert [p.name for p in ziel.rglob("*") if p.is_file()] == ["alt.pdf"]


def test_zu_wenig_platz_vor_der_ersten_aenderung(quelle, tmp_path):
    ziel = _volumes(tmp_path)
    daten = _archiv(quelle)
    with pytest.raises(SicherungsFehler, match="Zu wenig freier Speicher"):
        gs.uebernehmen(io.BytesIO(daten), ziel, "probe", "", 10 ** 18)
    assert not [p for p in ziel.rglob("*") if p.is_file()]


def test_probe_ohne_zugang_und_ohne_warteschlange(quelle, tmp_path):
    daten = _archiv(quelle)
    for probe, erwartet in ((True, False), (False, True)):
        ort = tmp_path / f"einrichtung-{probe}"
        ort.mkdir()
        gs.pruefen(io.BytesIO(daten), tmp_path, ort, probe)
        assert (ort / "geheimnisse/fee-agent").is_dir()
        assert (ort / "geheimnisse/fee-agent/paperless.json").exists() is erwartet
        assert not (ort / gs.STAND).exists()
        assert (ort / "geheimnisse/paperless/schluessel").stat().st_mode & 0o777 == 0o600
    ziel = _volumes(tmp_path, [v for v in gs.VOLUMES if v != "valkey-daten"])
    _uebernehmen(daten, ziel, "probe")
    assert not (ziel / "valkey-daten").exists()


def test_fee_datenbank_ist_vor_dem_ersten_start_angehalten(quelle, tmp_path):
    ziel = _volumes(tmp_path)
    _uebernehmen(_archiv(quelle), ziel, "ernstfall")
    with _db(ziel / gs.FEE_DB) as c:
        werte = {k: json.loads(v) for k, v in c.execute("SELECT key, value FROM settings")}
        assert werte["paperless"] == {"aktiv": False, "zugang": "a" * 16, "angehalten": True}
        assert werte["autosicherung"] == {"aktiv": False, "aktiv_seit": 0}
        assert c.execute("SELECT widerrufen_von FROM ki_freigaben").fetchall() == [("System",)]
        # Löschaufträge bleiben, auch erledigte
        assert c.execute("SELECT fee_id, geloescht FROM paperless_loeschungen "
                         "ORDER BY 1").fetchall() == [("fee-1", 0), ("fee-2", 9)]


def test_auch_aeltere_datenbanken_werden_angehalten(tmp_path):
    p = tmp_path / "alt.db"
    with _db(p) as c:
        c.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT)")
        c.execute("INSERT INTO settings VALUES('paperless', ?)", (json.dumps(
            {"aktiv": True, "zugang": "z"}),))
    gs.fee_anhalten(p)
    with _db(p) as c:
        assert json.loads(c.execute("SELECT value FROM settings").fetchone()[0]) == {
            "aktiv": False, "zugang": "z", "angehalten": True}


@pytest.mark.parametrize("wert", [
    '{"aktiv": false, "zugang": "z", "angehalten": true, "aktiv": true}', "kein JSON", "[]"])
def test_datenbank_die_sich_nicht_anhalten_laesst(tmp_path, wert):
    """Doppelte Schlüssel: SQLite ändert den ersten, FEE-Agent liest den letzten."""
    _fee_db(tmp_path / "x.db", paperless=wert)
    with pytest.raises((SicherungsFehler, sqlite3.Error, TypeError, ValueError)):
        gs.fee_anhalten(tmp_path / "x.db")


def test_ausloeser_in_der_datenbank_heben_das_anhalten_nicht_auf(tmp_path):
    _fee_db(tmp_path / "x.db", paperless={"aktiv": True, "zugang": "z"})
    with _db(tmp_path / "x.db") as c:
        c.execute("""CREATE TRIGGER boese AFTER UPDATE ON settings WHEN NEW.value NOT LIKE '%boese%'
            BEGIN UPDATE settings SET value='{"aktiv":true,"zugang":"z","x":"boese"}'
            WHERE key=NEW.key; END""")
    with pytest.raises(SicherungsFehler, match="anhalten"):
        gs.fee_anhalten(tmp_path / "x.db")


# ---------------------------------------------------------------- Schlüssel und Ziel

def _schluessel_db(p, keys, **mehr):  # noqa: F811
    _fee_db(p, autosicherung={"schluessel": keys["gut"], "fingerabdruck": keys["fpr"],
                              "bestaetigt_am": 1, **mehr})


@brauchtgpg
def test_nur_bestaetigter_gueltiger_schluessel(tmp_path, keys):  # noqa: F811
    _schluessel_db(tmp_path / "gut.db", keys)
    assert gs.schluessel_lesen(tmp_path / "gut.db")["fingerabdruck"] == keys["fpr"]
    for nr, mehr in enumerate(({"bestaetigt_am": 0}, {"schluessel": ""},
                               {"schluessel": keys["alt"]}, {"schluessel": keys["zweiter"]},
                               {"fingerabdruck": "0" * 40})):
        _schluessel_db(tmp_path / f"{nr}.db", keys, **mehr)
        with pytest.raises(SicherungsFehler):
            gs.schluessel_lesen(tmp_path / f"{nr}.db")
    with pytest.raises(SicherungsFehler, match="nicht lesbar"):
        gs.schluessel_lesen(tmp_path / "fehlt.db")


@brauchtgpg
def test_strom_nur_fuer_diesen_schluessel(quelle, tmp_path, keys):  # noqa: F811
    from feeagent import schluessel
    datei = tmp_path / "archiv.gpg"
    with open(datei, "wb") as f:
        summe, laenge = schluessel.strom_verschluesseln(
            keys["gut"], keys["fpr"], lambda s: gs.schreiben(quelle, s, {}), f)
    daten = datei.read_bytes()
    assert (hashlib.sha256(daten).hexdigest(), len(daten)) == (summe, laenge)
    assert b"brief.pdf" not in daten
    schluessel.empfaenger_pruefen(keys["gut"], keys["fpr"], datei)
    klar = _gpg(keys["home"], "--decrypt", str(datei)).stdout
    assert _pruefen(klar, tmp_path)["paperless"]
    for schlecht in (lambda: klar, lambda: _gpg(keys["home"], "--trust-model", "always", "-r",
                                                "gut@", "-r", "zweiter@", "--encrypt",
                                                eingabe=b"x").stdout):
        datei.write_bytes(schlecht())
        with pytest.raises(SicherungsFehler, match="nicht nur für"):
            schluessel.empfaenger_pruefen(keys["gut"], keys["fpr"], datei)


@brauchtgpg
def test_abgebrochener_strom_ist_nie_ein_vollstaendiges_archiv(keys):  # noqa: F811
    """gpg darf nach einem Fehler nicht noch ein gültiges Ende schreiben."""
    from feeagent import schluessel
    aus = io.BytesIO()

    def schreiben(strom):
        strom.write(b"x" * 100_000)
        raise SicherungsFehler("erfundener Fehler")
    with pytest.raises(SicherungsFehler, match="erfunden"):
        schluessel.strom_verschluesseln(keys["gut"], keys["fpr"], schreiben, aus)
    r = _gpg(keys["home"], "--decrypt", eingabe=aus.getvalue())
    assert r.returncode != 0

    class Voll(io.BytesIO):
        def write(self, b):
            raise OSError(28, "voll")
    with pytest.raises(OSError):
        schluessel.strom_verschluesseln(keys["gut"], keys["fpr"],
                                        lambda s: s.write(b"x" * 10_000_000), Voll())


@pytest.fixture()
def hilfsorte(tmp_path, monkeypatch, quelle):
    """Die festen Orte der Hilfscontainer. Das Ziel gilt als anderer Datenträger."""
    from feeagent import db, sicherungsziel
    monkeypatch.setattr(db, "DB_PATH", db.DB_PATH)  # _ziel() ändert es im Hilfscontainer
    monkeypatch.setenv("FEE_BACKUP_EXTERN", "")
    for name in ("ARBEIT", "ZIEL"):
        p = tmp_path / name.lower()
        p.mkdir()
        monkeypatch.setattr(gs, name, p)
    monkeypatch.setattr(gs, "QUELLE", quelle)
    monkeypatch.setattr(sicherungsziel, "_geraete", lambda m: set())
    return gs.ZIEL


def test_ziel_braucht_marke_platz_und_anderen_datentraeger(hilfsorte, monkeypatch):
    from feeagent import sicherungsziel
    with pytest.raises(SicherungsFehler, match="eingehängt"):  # NAS fehlt, Ordner ist leer
        gs.ziel_pruefen(1)
    (hilfsorte / gs.ZIELMARKE).touch()
    gs.ziel_pruefen(1)
    with pytest.raises(SicherungsFehler, match="Zu wenig"):
        gs.ziel_pruefen(10 ** 18)
    hilfsorte.chmod(0o500)
    with pytest.raises(SicherungsFehler, match="schreiben"):
        gs.ziel_pruefen(1)
    hilfsorte.chmod(0o700)
    monkeypatch.setattr(sicherungsziel, "_geraete", lambda m: {os.stat(hilfsorte).st_dev})
    with pytest.raises(SicherungsFehler, match="demselben Datenträger"):
        gs.ziel_pruefen(1)


@brauchtgpg
def test_ablegen_prueft_und_ueberschreibt_nie(hilfsorte, keys, monkeypatch):  # noqa: F811
    from feeagent import schluessel
    arbeit = gs.ARBEIT
    (arbeit / "schluessel.json").write_text(json.dumps(
        {"schluessel": keys["gut"], "fingerabdruck": keys["fpr"]}))
    with open(arbeit / "archiv.gpg", "wb") as f:
        summe, laenge = schluessel.strom_verschluesseln(
            keys["gut"], keys["fpr"], lambda s: s.write(b"erfunden"), f)
    with pytest.raises(SicherungsFehler, match="eingehängt"):  # inzwischen ausgehängt
        gs.ablegen("a.gpg", summe, laenge)
    (hilfsorte / gs.ZIELMARKE).touch()
    with pytest.raises(SicherungsFehler, match="unvollständig"):
        gs.ablegen("a.gpg", summe, laenge + 1)
    gs.ablegen("a.gpg", summe, laenge)
    assert (hilfsorte / "a.gpg").stat().st_mode & 0o777 == 0o600
    fremd = _gpg(keys["home"], "--trust-model", "always", "-r", "gut@", "-r", "zweiter@",
                 "--encrypt", eingabe=b"x").stdout
    gut = (arbeit / "archiv.gpg").read_bytes()
    (arbeit / "archiv.gpg").write_bytes(fremd)
    with pytest.raises(SicherungsFehler, match="nicht nur für"):
        gs.ablegen("c.gpg", hashlib.sha256(fremd).hexdigest(), len(fremd))
    (arbeit / "archiv.gpg").write_bytes(gut)
    (hilfsorte / "b.gpg").write_text("alt")
    with pytest.raises(OSError):
        gs.ablegen("b.gpg", summe, laenge)
    assert (hilfsorte / "b.gpg").read_text() == "alt"
    assert sorted(p.name for p in hilfsorte.iterdir()) == [gs.ZIELMARKE, "a.gpg", "b.gpg"]


# ---------------------------------------------------------------- Skripte mit nachgebildetem Docker

DOCKER = r'''#!/bin/sh
# Nachbildung: laufende Container sind Dateien in $NACHBAU/laeuft
cd "$NACHBAU"
echo "$*" >> aufrufe
case "$1 $2" in
    "compose --profile")
        case "$*" in
            *--images*) echo abbild ;;
            *) cat konfig ;;
        esac ;;
    "compose config") echo fee-agent ;;
    "image inspect") echo sha256:abbild ;;
    "volume inspect") grep -qx "$3" volumes ;;
    "volume ls"|"ps -aq") ;;
    "ps -q")
        case "$*" in *service=*)
            for d in fee-agent paperless valkey; do
                case "$*" in *"service=$d "*) [ ! -e "laeuft/$d" ] || echo "$d" ;; esac
            done ;;
        esac ;;
    "inspect -f")
        case "$*" in
            *ExitCode*) echo 0 ;;
            *) [ -e "laeuft/$4" ] && echo "running healthy" || echo exited ;;
        esac ;;
    "stop -t") rm -f "laeuft/$4" ;;
    start*) [ ! -e startfehler ] && touch "laeuft/$2" ;;
    run*)
        case "$*" in
            *groesse*) echo 1000 ;;
            *" sichern "*) sleep "$(cat dauer)"; exit 1 ;;
            *valkey-server*) echo 0 ;;
        esac ;;
esac
'''
KONFIG = """name: fee-test
services:
  valkey:
    image: valkey:test
networks:
  aussen:
    ipam:
      config:
        - subnet: 10.231.77.0/28
volumes:
  caddy-daten:
    name: fee-test_caddy-daten
  fee-daten:
    name: fee-test_fee-daten
  paperless-daten:
    name: fee-test_paperless-daten
  paperless-dokumente:
    name: fee-test_paperless-dokumente
  valkey-daten:
    name: fee-test_valkey-daten
"""
ANDERES_GERAET = Path("/dev/shm")


@pytest.fixture()
def nachbau(tmp_path, monkeypatch):
    ort, n = tmp_path / "fee", tmp_path / "nachbau"
    shutil.copytree(REPO / "docker", ort / "docker")
    (n / "laeuft").mkdir(parents=True)
    (n / "bin").mkdir()
    (n / "bin/docker").write_text(DOCKER)
    (n / "bin/docker").chmod(0o755)
    (n / "konfig").write_text(KONFIG)
    (n / "volumes").write_text("".join(f"fee-test_{v}\n" for v in gs.VOLUMES))
    (n / "dauer").write_text("0")
    monkeypatch.setenv("NACHBAU", str(n))
    monkeypatch.setenv("PATH", f"{n}/bin:{os.environ['PATH']}")
    for name in [k for k in os.environ if k.startswith(("COMPOSE_", "FEE_"))]:
        monkeypatch.delenv(name)  # wiederherstellen.sh lehnt Werte aus der Shell ab
    return ort, n


skripte = pytest.mark.skipif(os.getuid() != 1000 or not shutil.which("flock"),
                             reason="Die Skripte verlangen flock und Benutzer 1000 oder root")


@pytest.fixture()
def nas():
    if not os.access(ANDERES_GERAET, os.W_OK) or \
            ANDERES_GERAET.stat().st_dev == os.stat("/").st_dev:
        pytest.skip("kein zweites Dateisystem ohne root")
    p = Path(subprocess.run(["mktemp", "-d", "-p", str(ANDERES_GERAET)], check=True,
                            capture_output=True, text=True).stdout.strip())
    yield p
    shutil.rmtree(p)


def _sichern(ort, *args):
    return subprocess.Popen(["docker/sichern.sh", *map(str, args)], cwd=ort, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def _aufrufe(n, anfang):
    return [z for z in (n / "aufrufe").read_text().splitlines() if z.startswith(anfang)]


@skripte
@pytest.mark.parametrize("laeuft", [["fee-agent"], ["fee-agent", "valkey"], [],
                                    ["fee-agent", "paperless", "valkey"]])
def test_nach_einem_fehler_laeuft_genau_das_wieder(nachbau, nas, laeuft):
    ort, n = nachbau
    (ort / ".env").touch()
    (ort / "geheimnisse").mkdir()
    for d in laeuft:
        (n / "laeuft" / d).touch()
    p = _sichern(ort, nas)
    ausgabe = p.communicate(timeout=60)[0]
    assert p.returncode == 1, ausgabe
    assert sorted(x.name for x in (n / "laeuft").iterdir()) == sorted(laeuft)
    assert [z.split()[1] for z in _aufrufe(n, "start")] == [
        d for d in ("valkey", "paperless", "fee-agent") if d in laeuft]
    assert not (ort / ".gesamtsicherung/lauf").exists() and not list(nas.iterdir())


@skripte
def test_fehlschlag_steht_auf_der_statusseite(nachbau, nas):
    ort, n = nachbau
    (ort / ".env").touch()
    (ort / "geheimnisse/fee-agent").mkdir(parents=True)
    stand = ort / "geheimnisse/fee-agent/gesamtsicherung.json"
    stand.write_text('{"format": 1, "zeit": 1700000000, "offline": 1700000500}\n')
    vorher = int(time.time())
    p = _sichern(ort, nas)
    assert p.communicate(timeout=60)[0] and p.returncode == 1
    d = json.loads(stand.read_text())
    assert d["zeit"] == 1700000000 and d["offline"] == 1700000500 and d["fehler"] >= vorher
    assert [x.name for x in stand.parent.iterdir()] == ["gesamtsicherung.json"]
    stand.unlink()
    stand.symlink_to(ort / "anderswo.json")  # nie über eine Verknüpfung schreiben
    _sichern(ort, nas).communicate(timeout=60)
    assert not (ort / "anderswo.json").exists()


@skripte
@pytest.mark.parametrize("tage", ["0", "x", "09", "-1"])
def test_aufbewahrung_muss_eine_zahl_sein(nachbau, nas, tage, monkeypatch):
    ort, n = nachbau
    monkeypatch.setenv("FEE_GESAMT_TAGE", tage)
    p = _sichern(ort, nas)
    assert "FEE_GESAMT_TAGE" in p.communicate(timeout=60)[0] and p.returncode == 1


DRITTES_GERAET = Path(f"/run/user/{os.getuid()}")


@skripte
def test_offline_kopie(nachbau, nas):
    if not DRITTES_GERAET.is_dir() or len({os.stat(x).st_dev for x in (
            "/", ANDERES_GERAET, DRITTES_GERAET)}) < 3:
        pytest.skip("kein drittes Dateisystem")
    ort, _ = nachbau
    (ort / "geheimnisse/fee-agent").mkdir(parents=True)
    stand = ort / "geheimnisse/fee-agent/gesamtsicherung.json"
    stand.write_text('{"format": 1, "zeit": 1700000000}\n')
    usb = Path(tempfile.mkdtemp(dir=DRITTES_GERAET))
    try:
        def kopie(*orte):
            r = subprocess.run(["docker/offline-kopie.sh", *map(str, orte)], cwd=ort,
                               capture_output=True, text=True, timeout=60)
            return r.returncode, r.stdout + r.stderr
        assert kopie(nas, usb) == (1, "Abbruch: Auf dem NAS liegt keine Gesamtsicherung.\n")
        alt, neu = (f"fee-gesamt-2026060{t}-020000-0a1b2c3d.tar.gpg" for t in (1, 2))
        (nas / alt).write_bytes(b"alt")
        (nas / neu).write_bytes(b"neu" * 1000)
        (nas / "fee-gesamt-29991231-000000-xxxxxxxx.tar.gpg").write_bytes(b"fremd")
        for falsch in ((nas, nas), (nas, ort), (nas, "relativ"), (nas, usb / "fehlt")):
            assert kopie(*falsch)[0] == 1 and not list(usb.iterdir())
        assert "offline" not in stand.read_text()
        rc, aus = kopie(nas, usb)
        assert rc == 0, aus
        assert [x.name for x in usb.iterdir()] == [neu] and (usb / neu).read_bytes() == b"neu" * 1000
        d = json.loads(stand.read_text())
        assert d["zeit"] == 1700000000 and d["offline"] > 1700000000
        (usb / neu).write_bytes(b"kaputt")  # wird nie ersetzt, nur verglichen
        rc, aus = kopie(nas, usb)
        assert rc == 1 and "stimmt nicht" in aus and (usb / neu).read_bytes() == b"kaputt"
    finally:
        shutil.rmtree(usb)


@skripte
def test_abbruch_und_gleichzeitiger_lauf(nachbau, nas):
    ort, n = nachbau
    (ort / ".env").touch()
    (ort / "geheimnisse").mkdir()
    (n / "laeuft/fee-agent").touch()
    (n / "dauer").write_text("20")
    p = _sichern(ort, nas)
    for _ in range(100):
        if (n / "aufrufe").exists() and any(" sichern " in z for z in _aufrufe(n, "run")):
            break
        time.sleep(0.1)
    zweiter = _sichern(ort, nas)
    assert "läuft schon" in zweiter.communicate(timeout=20)[0] and zweiter.returncode == 1
    assert not (n / "laeuft/fee-agent").exists()
    beginn = time.monotonic()
    p.terminate()
    p.wait(30)
    p.stdout.close()
    assert p.returncode == 143 and time.monotonic() - beginn < 10  # wartet nicht auf das Archiv
    assert (n / "laeuft/fee-agent").exists()


@skripte
def test_geschlossene_ausgabe_laesst_keinen_dienst_aus(nachbau, nas):
    """Wie „sichern.sh … | head“: SIGPIPE beendet die Shell sonst ohne Aufräumen."""
    ort, n = nachbau
    (ort / ".env").touch()
    (ort / "geheimnisse").mkdir()
    for d in ("fee-agent", "valkey"):
        (n / "laeuft" / d).touch()
    lesen, schreiben = os.pipe()
    p = subprocess.Popen(["docker/sichern.sh", str(nas)], cwd=ort, stdout=schreiben,
                         stderr=schreiben, preexec_fn=lambda: signal.signal(
                             signal.SIGPIPE, signal.SIG_DFL))
    os.close(schreiben)
    ausgabe = b""
    while b"FEE-Agent wird angehalten" not in ausgabe:
        ausgabe += os.read(lesen, 100)
    os.close(lesen)
    assert p.wait(30) != 0
    assert sorted(x.name for x in (n / "laeuft").iterdir()) == ["fee-agent", "valkey"]
    assert not (ort / ".gesamtsicherung/lauf").exists()


@skripte
def test_fehlgeschlagener_neustart_hat_eigenen_fehlercode(nachbau, nas):
    ort, n = nachbau
    (ort / ".env").touch()
    (ort / "geheimnisse").mkdir()
    (n / "laeuft/fee-agent").touch()
    (n / "startfehler").touch()
    p = _sichern(ort, nas)
    ausgabe = p.communicate(timeout=60)[0]
    assert p.returncode == 2 and "läuft ein Dienst nicht richtig" in ausgabe


@skripte
def test_falsches_ziel_haelt_nichts_an(nachbau, nas, tmp_path):
    ort, n = nachbau
    (ort / ".env").touch()
    (ort / "geheimnisse").mkdir()
    (n / "laeuft/fee-agent").touch()
    (nas / "link").symlink_to(nas)
    for falsch in (tmp_path / "fehlt", nas / "link", "relativ", nas / "a,b"):
        p = _sichern(ort, falsch)
        assert "Abbruch" in p.communicate(timeout=60)[0] and p.returncode == 1
    assert not _aufrufe(n, "stop -t 30") and (n / "laeuft/fee-agent").exists()


@skripte
def test_wiederherstellen_nur_in_eine_leere_installation(nachbau, tmp_path):
    ort, n = nachbau
    archiv = tmp_path / "a.tar"
    archiv.touch()
    (n / "volumes").write_text("")

    def lauf(*args):
        r = subprocess.run(["docker/wiederherstellen.sh", *args, str(archiv)], cwd=ort,
                           capture_output=True, text=True, timeout=60)
        assert r.returncode == 1
        assert not (n / "aufrufe").exists() or not (
            _aufrufe(n, "volume create") or _aufrufe(n, "run"))
        return r.stderr

    _datei(ort / "geheimnisse/paperless/schluessel", "alt")
    assert "hat schon Inhalt" in lauf()
    shutil.rmtree(ort / "geheimnisse")
    assert ".env fehlt" in lauf("--ernstfall")
    _datei(ort / ".env.aus-sicherung", "alt")
    assert "gibt es schon" in lauf()
    (ort / ".env.aus-sicherung").unlink()
    _datei(ort / ".env", "alt")
    assert "keine Probe-Umgebung" in lauf()
    probe = "x-fee-probe: true\n" + KONFIG.replace("10.231.77", "10.231.78")
    for konfig, grund in (
            (probe.replace("fee-test\n", "fee-kanzlei\n", 1), "eigenen COMPOSE_PROJECT_NAME"),
            (probe.replace("10.231.78", "10.231.77"), "eigenen FEE_DOCKER_PRAEFIX"),
            (probe + "        host_ip: 0.0.0.0\n", "nur über 127.0.0.1"),
            (probe + "      FEE_BACKUP_EXTERN: /sicherung\n", "kein Sicherungsziel"),
            (probe + "  ki:\n", "keine Verbindung nach außen")):
        (n / "konfig").write_text(konfig)
        assert grund in lauf()
    assert "gehört zu einer Probe" in lauf("--ernstfall")
    (n / "konfig").write_text(KONFIG)
    for v in ("fee-daten", "caddy-daten"):
        (n / "volumes").write_text(f"fee-test_{v}\n")
        assert "gibt es schon" in lauf("--ernstfall")
    assert (ort / ".env").read_text() == "alt"


def test_probe_umgebung_ist_abgeschottet():
    """Alle neun geplanten Aufgaben von Paperless 3.5.1 sind aus, alles andere ist abgetrennt."""
    text = (REPO / "docker-compose.probe.yml").read_text(encoding="utf-8")
    assert text.count("_CRON: disable") == 9
    for name in ("EMAIL_TASK", "TRAIN_TASK", "INDEX_TASK", "SANITY_TASK", "EMPTY_TRASH_TASK",
                 "WORKFLOW_SCHEDULED_TASK", "LLM_INDEX_TASK", "SHARE_LINK_BUNDLE_CLEANUP",
                 "SESSION_CLEANUP_TASK"):
        assert f"PAPERLESS_{name}_CRON: disable" in text
    for name in ("FEE_PAPERLESS_URL", "FEE_PAPERLESS_ZUGANG", "FEE_BACKUP_EXTERN"):
        assert f'{name}: ""' in text
    ports = [z for z in text.splitlines() if "published" in z]
    assert len(ports) == 2 and all("host_ip: 127.0.0.1," in z for z in ports)
    assert "ports: !override" in text and "volumes: !override" in text


def test_hilfscontainer_haben_nur_die_noetigen_rechte():
    import re
    skript = {n: (REPO / "docker" / n).read_text(encoding="utf-8")
              for n in ("gemeinsam.sh", "sichern.sh", "wiederherstellen.sh")}
    for teil in ("--network none", "--read-only", "--cap-drop ALL", "--pull never",
                 "no-new-privileges:true", "--log-driver none"):
        assert teil in skript["gemeinsam.sh"]
    assert re.findall(r"--cap-add (\w+)", "".join(skript.values())) == ["DAC_READ_SEARCH", "CHOWN"]
    # Beim Sichern ist nur der Zielordner beschreibbar
    for z in re.findall(r"--mount \"?([^\"]+)", skript["sichern.sh"]):
        assert "readonly" in z or z == "type=bind,src=$ziel,dst=/ziel"
    assert not re.search(r"docker\.sock|--privileged|down -v|prune|volume rm -",
                         "".join(skript.values()))
    assert "docker run" not in skript["sichern.sh"] + skript["wiederherstellen.sh"]


# ---------------------------------------------------------------- Statusseite

def test_letzte_gesamtsicherung_wird_nicht_blind_uebernommen(tmp_path, monkeypatch):
    datei = tmp_path / "stand.json"
    monkeypatch.setenv("FEE_GESAMTSICHERUNG", str(datei))
    leer = {"zeit": 0, "fehler": 0, "offline": 0}
    assert gs.letzte() == leer
    jetzt = int(time.time())
    datei.write_text(json.dumps({"format": 1, "zeit": jetzt - 5}))
    assert gs.letzte() == {**leer, "zeit": jetzt - 5}
    datei.write_text(json.dumps({"format": 1, "zeit": 7, "fehler": jetzt + 9999, "offline": 9}))
    assert gs.letzte() == {"zeit": 7, "fehler": 0, "offline": 9}
    for schlecht in ("", "x", "[]", "null", '{"zeit": 5}', '{"format": 1, "zeit": "5"}',
                     '{"format": 1, "zeit": true}', '{"format": 1, "zeit": -5}',
                     json.dumps({"format": 1, "zeit": jetzt + 9999}),
                     json.dumps({"format": 1, "zeit": 5, "x": "y" * 500})):
        datei.write_text(schlecht)
        assert gs.letzte() == leer, schlecht
    datei.unlink()
    datei.symlink_to(tmp_path / "ziel.json")
    (tmp_path / "ziel.json").write_text('{"format": 1, "zeit": 5}')
    assert gs.letzte() == leer
    datei.unlink()
    os.mkfifo(datei)
    assert gs.letzte() == leer
    monkeypatch.delenv("FEE_GESAMTSICHERUNG")
    assert gs.letzte() == leer


def test_aufraeumen_behaelt_die_neuesten_und_fremde_dateien(hilfsorte):
    tag = 86400
    jetzt = time.mktime(time.strptime("20260601-120000", "%Y%m%d-%H%M%S"))

    def name(tage_alt, kennung="0a1b2c3d"):
        return f"fee-gesamt-{time.strftime('%Y%m%d-%H%M%S', time.localtime(jetzt - tage_alt * tag))}-{kennung}.tar.gpg"
    with pytest.raises(SicherungsFehler, match="eingehängt"):  # ohne Marke nie löschen
        gs.aufraeumen(90, jetzt)
    (hilfsorte / gs.ZIELMARKE).touch()
    with pytest.raises(SicherungsFehler, match="mindestens 1"):
        gs.aufraeumen(0, jetzt)
    alle = [name(t) for t in (0, 1, 89, 91, 200)]
    fremd = ["fee-gesamt-alt.tar.gpg", f".{name(300)}.part", name(400, "ZZZZZZZZ"), "notiz.txt"]
    for n in alle + fremd:
        (hilfsorte / n).write_text("x")
    (hilfsorte / name(500)).mkdir()  # nur normale Dateien
    assert gs.aufraeumen(90, jetzt) == 2
    assert {p.name for p in hilfsorte.iterdir()} == {gs.ZIELMARKE, *alle[:3], *fremd, name(500)}
    # Alle uralt (z. B. nach einer langen Pause): die drei neuesten bleiben trotzdem
    for n in alle[:3]:
        (hilfsorte / n).unlink()
    alt = [name(t) for t in (1000, 1001, 1002, 1003)]
    for n in alt:
        (hilfsorte / n).write_text("x")
    assert gs.aufraeumen(90, jetzt) == 1
    assert {p.name for p in hilfsorte.iterdir()} >= set(alt[:3]) and not (hilfsorte / alt[3]).exists()


def test_status_nur_fuer_admins_und_ohne_namen(client, test_env):
    from conftest import konto
    from fastapi.testclient import TestClient

    from feeagent import db, server
    client.post("/api/mandates", json={"slug": "geheimfall", "anzeigename": "Geheim"})
    db.paperless_aendern(lambda c: c.update(aktiv=True, zugang="a" * 16))
    assert db.uebergabe_neu("geheimfall", "geheim.pdf", "fee-" + "0" * 32)
    db.audit("chefin", "sicherung", "", "/pfad/geheim.zip")
    r = client.get("/api/status")
    s = r.json()
    assert r.status_code == 200 and s["datenbank"] is True and s["speicher"][0]["frei"] > 0
    assert s["paperless"]["zahlen"]["wartet"] == 1 and s["sicherung"]["von_hand"]
    assert s["paperless"]["stoerung"] == "Paperless ist nicht eingerichtet"
    assert "geheim" not in r.text and "fee-0" not in r.text and "/pfad" not in r.text
    konto("otto")
    otto = TestClient(server.app, client=("127.0.0.1", 5))
    assert otto.get("/api/status").status_code == 401
    otto.post("/api/login", json={"username": "otto", "password": "test"})
    assert otto.get("/api/status").status_code == 403


def test_status_wartet_auf_keine_sperre_und_aendert_nichts(client):
    from feeagent import analysen, autosicherung, db, sicherung
    vorher = sqlite3.connect(db.DB_PATH)
    stand = vorher.execute("PRAGMA data_version").fetchone()
    schreiber = sqlite3.connect(db.DB_PATH, isolation_level=None, check_same_thread=False)
    schreiber.execute("BEGIN IMMEDIATE")
    schreiber.execute("INSERT INTO settings VALUES('lange-aktion','1')")
    ergebnis = {}
    with sicherung.sperre, autosicherung.lauf_sperre, analysen.fall_sperre:
        t = threading.Thread(target=lambda: ergebnis.update(r=client.get("/api/status")))
        t.start()
        t.join(3)
        assert not t.is_alive()
    schreiber.execute("ROLLBACK")
    schreiber.close()
    assert ergebnis["r"].status_code == 200
    assert vorher.execute("PRAGMA data_version").fetchone() == stand
    vorher.close()


def test_haengendes_paperless_bremst_nur_kurz(client, tmp_path, monkeypatch):
    from feeagent import paperless
    zugang = tmp_path / "zugang.json"
    zugang.write_text(json.dumps({"token": "b" * 40, "nutzer_id": 1, "feld_id": 1,
                                  "kennung": "a" * 16}))
    with socket.create_server(("127.0.0.1", 0)) as s:  # nimmt an, antwortet nie
        monkeypatch.setenv("FEE_PAPERLESS_URL", f"http://127.0.0.1:{s.getsockname()[1]}")
        monkeypatch.setenv("FEE_PAPERLESS_ZUGANG", str(zugang))
        monkeypatch.setattr(paperless, "STATUS_S", 0.3)
        beginn = time.monotonic()
        r = client.get("/api/status")
        assert r.json()["paperless"]["stoerung"] == "Paperless ist nicht erreichbar"
        assert time.monotonic() - beginn < 3 and "b" * 40 not in r.text
        # Schon genug Abfragen hängen: sofort antworten
        assert paperless._status.acquire(blocking=False) and \
            paperless._status.acquire(blocking=False)
        try:
            assert "antwortet gerade nicht" in paperless.erreichbar()
        finally:
            paperless._status.release(2)


# ---------------------------------------------------------------- Funktionsprüfung

def test_funktionspruefung(test_env, monkeypatch, capfd):
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from feeagent import db, gesundheit

    class Antwort(BaseHTTPRequestHandler):
        status = 403  # so weist die Netzsperre den eigenen Container ab

        def do_GET(self):
            self.send_response(self.status)
            self.end_headers()

        def log_message(self, *a):
            pass
    server = HTTPServer(("127.0.0.1", 0), Antwort)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("FEE_BIND", "127.0.0.1")
    monkeypatch.setenv("FEE_AGENT_PORT", str(server.server_port))
    try:
        assert gesundheit.gesund()
        schreiber = sqlite3.connect(db.DB_PATH, isolation_level=None)
        for art in ("IMMEDIATE", "EXCLUSIVE"):  # lange Schreibaktion
            schreiber.execute(f"BEGIN {art}")
            schreiber.execute("INSERT OR REPLACE INTO settings VALUES('x','1')")
            beginn = time.monotonic()
            assert gesundheit.gesund() and time.monotonic() - beginn < 1
            schreiber.execute("ROLLBACK")
        schreiber.close()
        Antwort.status = 500
        assert not gesundheit.gesund()
        Antwort.status = 200
        monkeypatch.setattr(db, "DB_PATH", db.DB_PATH.with_name("fehlt.db"))
        assert not gesundheit.gesund() and not db.DB_PATH.exists()
        db.DB_PATH.write_text("keine Datenbank")
        assert not gesundheit.gesund()
    finally:
        server.shutdown()
        server.server_close()
    assert not gesundheit.gesund()
    assert capfd.readouterr() == ("", "")


def test_dockerfile_nutzt_die_funktionspruefung():
    text = (REPO / "Dockerfile").read_text(encoding="utf-8")
    assert 'CMD ["python", "-m", "feeagent.gesundheit"]' in text


def test_werte_aus_der_shell_und_probe_sichern(nachbau, nas, tmp_path):
    """Shell-Werte gingen bei jedem späteren docker compose vor .env. Eine Probe nie aufs NAS."""
    ort, n = nachbau
    archiv = tmp_path / "a.tar"
    archiv.touch()
    (n / "volumes").write_text("")
    sauber = {k: v for k, v in os.environ.items() if not k.startswith(("COMPOSE_", "FEE_"))}

    def lauf(frueh=True, **env):
        r = subprocess.run(["docker/wiederherstellen.sh", str(archiv)], cwd=ort, text=True,
                           capture_output=True, timeout=60, env={**sauber, **env})
        assert r.returncode == 1 and (not frueh or not (n / "aufrufe").exists())
        return r.stderr

    assert "COMPOSE_FILE ist in der Shell gesetzt" in lauf(COMPOSE_FILE="docker-compose.yml")
    assert "FEE_LAN_IP ist in der Shell gesetzt" in lauf(FEE_LAN_IP="0.0.0.0")
    _datei(ort / ".env", "COMPOSE_PROJECT_NAME=fee-probe\n")
    assert "anders gesetzt als in .env" in lauf(COMPOSE_PROJECT_NAME="fee-kanzlei")
    assert "anders gesetzt" not in lauf(False, COMPOSE_PROJECT_NAME="fee-probe")

    (n / "konfig").write_text("x-fee-probe: true\n" + KONFIG.replace("10.231.77", "10.231.78"))
    p = _sichern(ort, nas)
    assert p.wait(60) == 1 and "Eine Probe wird nicht gesichert" in p.stdout.read()
    assert not _aufrufe(n, "stop") and not list(nas.glob("fee-gesamt-*"))


def test_server_ohne_zugriffsprotokoll(monkeypatch):
    """Es enthielte Portal-Links und Suchbegriffe, und Docker hebt es auf."""
    import uvicorn
    from feeagent import autosicherung, paperless, server
    aufrufe = []
    monkeypatch.setattr(autosicherung, "starten", lambda: None)
    monkeypatch.setattr(paperless, "starten", lambda: None)
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: aufrufe.append(k))
    for k in ("FEE_TLS_CERT", "FEE_TLS_KEY"):
        monkeypatch.delenv(k, raising=False)
    server.main()
    assert aufrufe and aufrufe[0]["access_log"] is False
