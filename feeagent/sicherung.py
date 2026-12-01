"""FEE-Agent sicherung – Datenbank und Mandate als geprüfte ZIP-Datei.

Grundlage für Sicherungen von Hand (dieses Modul) und automatische Sicherungen
(autosicherung.py). Datenbank und Dateien sind kein gemeinsamer Schnappschuss:
Erst wird die Datenbank kopiert, danach jede Datei einzeln.

Eine Sicherung auf einem anderen Gerät prüfen:
    python -m feeagent.sicherung --pruefen DATEI.zip
"""
import argparse
import errno
import filecmp
import hashlib
import json
import os
import secrets
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.parse import quote

from . import agent, db

FORMAT = 1
BLOCK = 1024 * 1024
RESERVE = 100 * BLOCK
MAX_MANIFEST = 200 * BLOCK
VERSUCHE = 3
GPG_ZEIT = 6 * 3600

# Schützt nur lokale Arbeit (Bauen, Prüfen, Verschlüsseln), nie Zugriffe auf das NAS:
# Hängt das NAS, gehen Sicherungen von Hand und das Löschen von Fällen weiter.
# Auch das endgültige Löschen hält sie, damit kein halb gelöschter Fall gesichert wird.
# shortcut: gilt nur in einem Serverprozess. Bei mehreren wäre eine Dateisperre nötig.
sperre = threading.Lock()

_in_arbeit: set = set()  # Arbeitsordner dieses Prozesses, die nicht aufgeräumt werden dürfen


class SicherungsFehler(RuntimeError):
    """Meldung für Admins. Enthält nie Fallnamen, Dateiinhalte oder Schlüssel."""


class Belegt(SicherungsFehler):
    """Es läuft schon eine Sicherung oder ein Fall wird gerade gelöscht."""


def meldung(e: BaseException) -> str:
    """Fehlertext ohne Pfade: Der Text eines OSError enthielte Fall- und Dateinamen."""
    if isinstance(e, SicherungsFehler):
        return str(e)
    if isinstance(e, OSError) and e.errno:
        return "Kein Speicherplatz mehr frei" if e.errno in (errno.ENOSPC, errno.EDQUOT) \
            else f"Dateifehler: {os.strerror(e.errno)}"
    return f"Unerwarteter Fehler ({type(e).__name__})"


# ---------------------------------------------------------------- Arbeitsordner

def _arbeit() -> Path:
    """Privater Ordner neben der Datenbank, nie auf dem Sicherungsziel."""
    p = db.DB_PATH.parent / "sicherung-arbeit"
    p.mkdir(parents=True, exist_ok=True, mode=0o700)
    st = p.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        raise SicherungsFehler("Der Arbeitsordner für Sicherungen ist nicht sicher")
    p.chmod(0o700)
    return p


def aufraeumen() -> None:
    """Eigene Reste abgebrochener Läufe entfernen. Der Aufrufer hält sperre."""
    for p in _arbeit().iterdir():
        if p.name.startswith("lauf-") and p not in _in_arbeit \
                and stat.S_ISDIR(p.lstat().st_mode):
            shutil.rmtree(p)


@contextmanager
def arbeitsordner():
    """Leerer Ordner für einen Lauf; wird am Ende immer gelöscht."""
    td = Path(tempfile.mkdtemp(prefix="lauf-", dir=_arbeit()))
    _in_arbeit.add(td)
    try:
        yield td
    finally:
        shutil.rmtree(td, ignore_errors=True)
        _in_arbeit.discard(td)


# ---------------------------------------------------------------- Bauen

def _faelle(wurzel: Path) -> list:
    """Namen aller Fallordner, auch im Archiv."""
    if not wurzel.exists():
        return []
    archiv = wurzel / "_archiv"
    return sorted(os.listdir(wurzel)) + [
        "_archiv/" + n for n in sorted(os.listdir(archiv) if archiv.is_dir() else ())]


def _ausgenommen(ordner: Path) -> set:
    """Nie mitsichern: Sicherungen, Arbeitsordner und die laufende Datenbank selbst."""
    return {Path(os.path.realpath(p)) for p in (
        ordner, _arbeit(), *(f"{db.DB_PATH}{e}" for e in ("", "-wal", "-shm", "-journal")))}


def _eintraege(wurzel: Path, aus: set):
    """Alle Ordner und Dateien als (Pfad, lstat). Unlesbares ist ein Fehler."""
    def fehler(e):
        raise e
    for oben, ordner, dateien in os.walk(wurzel, onerror=fehler):
        oben = Path(oben)
        behalten = []
        for name in sorted(ordner + dateien):
            p = oben / name
            # .geloescht-…: Reste eines endgültig gelöschten Falls
            if Path(os.path.realpath(oben)) / name in aus or (
                    oben == wurzel / "_archiv" and name.startswith(".geloescht-")):
                continue
            st = p.lstat()
            if stat.S_ISLNK(st.st_mode):
                continue
            if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                raise SicherungsFehler("Im Fallordner liegt eine Sonderdatei "
                                       "(z. B. Socket oder Pipe). Bitte entfernen.")
            if stat.S_ISDIR(st.st_mode):
                behalten.append(name)
            yield p, st
        ordner[:] = behalten


def _stand(st: os.stat_result) -> tuple:
    return st.st_ino, st.st_size, st.st_mtime_ns


def _kopieren(quelle: Path, ziel: Path) -> tuple:
    """Datei unverändert kopieren: (lstat, SHA-256). Ändert sie sich dabei: wiederholen."""
    for _ in range(VERSUCHE):
        fd = os.open(quelle, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with open(fd, "rb") as f, open(ziel, "wb") as z:
            vorher = os.fstat(fd)
            if not stat.S_ISREG(vorher.st_mode):
                raise SicherungsFehler("Eine Datei wurde während der Sicherung ersetzt")
            h, gelesen = hashlib.sha256(), 0
            while block := f.read(BLOCK):
                h.update(block)
                z.write(block)
                gelesen += len(block)
            if _stand(vorher) == _stand(os.fstat(fd)) == _stand(quelle.lstat()) \
                    and gelesen == vorher.st_size:
                return vorher, h.hexdigest()
    raise SicherungsFehler("Eine Datei ändert sich gerade. Bitte später erneut sichern.")


def _eintrag(name: str, st: os.stat_result) -> zipfile.ZipInfo:
    zeit = min(max(time.localtime(st.st_mtime)[:6], (1980, 1, 1, 0, 0, 0)),
               (2107, 12, 31, 23, 59, 59))
    info = zipfile.ZipInfo(name, zeit)
    info.external_attr = (st.st_mode & 0xFFFF) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    info.file_size = st.st_size  # damit sehr große Dateien ZIP64 bekommen
    return info


def _tabellen(c: sqlite3.Connection) -> dict:
    namen = [n for (n,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' "
                                     "AND name NOT LIKE 'sqlite~_%' ESCAPE '~' ORDER BY name")]
    return {n: c.execute('SELECT COUNT(*) FROM "' + n.replace('"', '""') + '"').fetchone()[0]
            for n in namen}


def anhalten(c: sqlite3.Connection) -> None:
    """Nur für Kopien und wiederhergestellte Datenbanken: Nichts darf von selbst weiterlaufen."""
    with c:
        # Wiederherstellen darf keine Cloud-Freigabe zurückbringen
        c.execute("UPDATE ki_freigaben SET widerrufen_von='System', widerrufen_am=?, "
                  "grund='Sicherungskopie' WHERE widerrufen_am=''",
                  (time.strftime("%Y-%m-%d %H:%M:%S"),))
        # Sonst schriebe eine Probe-Wiederherstellung auf das echte Ziel und räumte dort auf
        c.execute("UPDATE settings SET value=json_set(value, '$.aktiv', json('false'), "
                  "'$.aktiv_seit', 0) WHERE key='autosicherung'")
        # Ebenso Paperless: weder senden noch löschen, bis ein Admin fortsetzt
        c.execute("UPDATE settings SET value=json_set(value, '$.aktiv', json('false'), "
                  "'$.angehalten', json('true')) WHERE key='paperless'")


def _db_kopie(kopie: Path) -> dict:
    """Datenbank konsistent kopieren, auch im Betrieb; liefert die Zeilen je Tabelle."""
    kopie.unlink(missing_ok=True)
    with closing(db.conn()) as quelle, closing(sqlite3.connect(kopie)) as c:
        quelle.backup(c)
        anhalten(c)
        if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise SicherungsFehler("Datenbank ist beschädigt – keine Sicherung erstellt")
        return _tabellen(c)


def _platz_pruefen(wurzel: Path, aus: set, faktor: int) -> None:
    dateien = [st.st_size for _, st in _eintraege(wurzel, aus) if stat.S_ISREG(st.st_mode)] \
        if wurzel.exists() else []
    datenbank = sum(p.stat().st_size for e in ("", "-wal")
                    if (p := Path(f"{db.DB_PATH}{e}")).exists())
    noetig = faktor * (sum(dateien) + datenbank) + max(dateien, default=0) + datenbank + RESERVE
    if shutil.disk_usage(_arbeit()).free < noetig:
        raise SicherungsFehler("Zu wenig freier Speicher für die Sicherung "
                               f"(nötig sind etwa {noetig // BLOCK} MB)")


def bauen(td: Path, wurzel: Path, ordner: Path, *, faktor: int, streng: bool = False) -> Path:
    """Geprüfte ZIP-Datei in td bauen. Der Aufrufer hält sperre.

    streng (automatisch): Ein fehlender oder leerer Fallordner ist ein Fehler. Sonst
    würden Sicherungen ohne Fälle nach und nach die vollständigen ersetzen.
    """
    aus = _ausgenommen(ordner)
    fertig = td / "fertig.zip"
    try:
        _platz_pruefen(wurzel, aus, faktor)
        for _ in range(VERSUCHE):
            vorher = _faelle(wurzel)
            tabellen = _db_kopie(td / "feeagent.db")
            if streng and (not wurzel.is_dir() or (
                    tabellen.get("mandate_meta") and not set(vorher) - {
                        "_archiv", f"_archiv/{agent.kanzlei_ordner().name}"})):
                raise SicherungsFehler("Der Fallordner fehlt oder ist leer, obwohl die "
                                       "Datenbank Fälle enthält")
            _packen(fertig, td, wurzel, aus, tabellen)
            # Ein während des Kopierens verschobener Fall könnte sonst ganz fehlen
            if vorher == _faelle(wurzel):
                break
        else:
            raise SicherungsFehler("Fälle wurden während der Sicherung angelegt oder "
                                   "verschoben. Bitte später erneut sichern.")
    except OSError as e:
        raise SicherungsFehler(f"Sicherung nicht möglich. {meldung(e)}") from None
    (td / "feeagent.db").unlink()
    probe(fertig, td)
    return fertig


def _packen(fertig: Path, td: Path, wurzel: Path, aus: set, tabellen: dict) -> None:
    manifest = {"format": FORMAT, "erstellt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "tabellen": tabellen, "ordner": [], "dateien": {}}
    zwischen = td / "datei"

    def ablegen(z, name: str, quelle: Path) -> None:
        st, summe = _kopieren(quelle, zwischen)
        with open(zwischen, "rb") as f, z.open(_eintrag(name, st), "w") as ziel:
            shutil.copyfileobj(f, ziel, BLOCK)
        manifest["dateien"][name] = {"bytes": st.st_size, "sha256": summe}

    with zipfile.ZipFile(fertig, "w", zipfile.ZIP_DEFLATED) as z:
        ablegen(z, "feeagent.db", td / "feeagent.db")
        for p, st in _eintraege(wurzel, aus) if wurzel.exists() else ():
            name = "mandate/" + p.relative_to(wurzel).as_posix()
            if stat.S_ISDIR(st.st_mode):  # auch leere Ordner kommen so zurück
                info = _eintrag(name + "/", st)
                info.file_size, info.compress_type = 0, zipfile.ZIP_STORED
                z.writestr(info, b"")
                manifest["ordner"].append(name + "/")
            else:
                ablegen(z, name, p)
        # Festes Datum: ZIP kennt keine Jahre nach 2107, falls die Uhr falsch geht
        verzeichnis = zipfile.ZipInfo("manifest.json")
        verzeichnis.compress_type = zipfile.ZIP_DEFLATED
        verzeichnis.external_attr = (stat.S_IFREG | 0o600) << 16
        z.writestr(verzeichnis, json.dumps(manifest, ensure_ascii=False))
    zwischen.unlink(missing_ok=True)


# ---------------------------------------------------------------- Prüfen

def _name_pruefen(name: str) -> None:
    teile = name.removesuffix("/").split("/")
    # Unter Windows wären auch \ und Laufwerke gefährlich
    if any(t in ("", ".", "..") for t in teile) or "\0" in name or \
            (os.name == "nt" and set(name) & set('\\:')):
        raise SicherungsFehler("Die Sicherung enthält einen unsicheren Dateinamen")


def probe(datei: Path, arbeit: Path | None = None) -> dict:
    """Sicherung in einen eigenen, leeren Ordner entpacken und vollständig prüfen.

    Nutzt nie die laufende Datenbank oder den Fallordner. Liefert Angaben zum Inhalt.
    """
    try:
        with tempfile.TemporaryDirectory(prefix="pruefung-", dir=arbeit or datei.parent) as td, \
                zipfile.ZipFile(datei) as z:
            return _probe(z, Path(td))
    except SicherungsFehler:
        raise
    except OSError as e:
        raise SicherungsFehler(f"Die Prüfung ist nicht möglich. {meldung(e)}") from None
    except Exception as e:  # noqa: BLE001 – jede Unstimmigkeit heißt: nicht bestanden
        raise SicherungsFehler("Die Sicherung ist beschädigt oder unvollständig "
                               f"({type(e).__name__})") from None


def _probe(z: zipfile.ZipFile, td: Path) -> dict:
    infos = {i.filename: i for i in z.infolist()}
    if len(infos) != len(z.infolist()):
        raise SicherungsFehler("Die Sicherung enthält doppelte Dateinamen")
    for name, info in infos.items():
        _name_pruefen(name)
        if stat.S_IFMT(info.external_attr >> 16) not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise SicherungsFehler("Die Sicherung enthält Verknüpfungen oder Sonderdateien")
    if sum(i.file_size for i in infos.values()) + RESERVE > shutil.disk_usage(td).free:
        raise SicherungsFehler("Zu wenig freier Speicher, um die Sicherung zu prüfen")
    if "manifest.json" not in infos or infos["manifest.json"].file_size > MAX_MANIFEST:
        raise SicherungsFehler("Das Inhaltsverzeichnis fehlt oder ist zu groß")
    manifest = json.loads(z.read("manifest.json"))
    if manifest["format"] != FORMAT:
        raise SicherungsFehler("Dieses Sicherungsformat ist unbekannt")
    dateien = manifest["dateien"]
    if {n for n in infos if not n.endswith("/")} != {*dateien, "manifest.json"} or \
            sorted(n for n in infos if n.endswith("/")) != sorted(manifest["ordner"]):
        raise SicherungsFehler("Dateien und Inhaltsverzeichnis stimmen nicht überein")
    for name in manifest["ordner"]:
        (td / name).mkdir(parents=True, exist_ok=True)
    for name, soll in dateien.items():
        ziel = td / name
        ziel.parent.mkdir(parents=True, exist_ok=True)
        h, rest = hashlib.sha256(), soll["bytes"]
        if infos[name].file_size != rest:
            raise SicherungsFehler("Eine Datei hat die falsche Größe")
        with z.open(name) as f, open(ziel, "xb") as aus:
            while block := f.read(BLOCK):
                rest -= len(block)
                if rest < 0:
                    raise SicherungsFehler("Eine Datei hat die falsche Größe")
                h.update(block)
                aus.write(block)
        if rest or h.hexdigest() != soll["sha256"]:
            raise SicherungsFehler("Eine Datei ist verändert oder unvollständig")
    # Nur lesen: immutable legt auch keine Hilfsdateien an
    adresse = f"file:{quote(str(td / 'feeagent.db'))}?mode=ro&immutable=1"
    with closing(sqlite3.connect(adresse, uri=True)) as c:
        if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise SicherungsFehler("Die Datenbank in der Sicherung ist beschädigt")
        if _tabellen(c) != manifest["tabellen"]:
            raise SicherungsFehler("Die Zahl der Datenbankeinträge stimmt nicht")
    return {"erstellt": manifest["erstellt"], "dateien": len(dateien),
            "ordner": len(manifest["ordner"]), "eintraege": sum(manifest["tabellen"].values())}


# ---------------------------------------------------------------- Von Hand

def _verschluesseln(quelle: Path, passwort: str, td: Path) -> Path:
    """Verschlüsseln, zur Kontrolle wieder entschlüsseln und den Inhalt prüfen."""
    ziel, klar, home = td / "fertig.gpg", td / "probe.zip", td / "gpg"
    home.mkdir(mode=0o700)
    basis = ["gpg", "--batch", "--quiet", "--homedir", str(home), "--no-symkey-cache",
             "--pinentry-mode", "loopback", "--passphrase-fd", "0"]
    try:
        for args in (["--cipher-algo", "AES256", "--output", str(ziel),
                      "--symmetric", str(quelle)],
                     ["--output", str(klar), "--decrypt", str(ziel)]):
            r = subprocess.run(basis + args, input=passwort.encode() + b"\n",
                               capture_output=True, timeout=GPG_ZEIT)
            if r.returncode != 0:
                raise SicherungsFehler("Verschlüsselung fehlgeschlagen")
    finally:
        subprocess.run(["gpgconf", "--homedir", str(home), "--kill", "all"],
                       capture_output=True, timeout=30)
    if not filecmp.cmp(quelle, klar, shallow=False):
        raise SicherungsFehler("Verschlüsselte Sicherung ist fehlerhaft und wurde verworfen")
    quelle.unlink()
    probe(klar, td)
    return ziel


def _uebernehmen(fertig: Path, ziel: Path) -> None:
    """In den Sicherungsordner verschieben, ohne dass dort halbe Dateien sichtbar werden."""
    fertig.chmod(0o600)
    try:
        fertig.rename(ziel)
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
        teil = ziel.with_name(f".fee_teil_{secrets.token_hex(8)}")  # anderes Dateisystem
        try:
            with open(fertig, "rb") as f, open(
                    os.open(teil, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as z:
                shutil.copyfileobj(f, z, BLOCK)
                z.flush()
                os.fsync(z.fileno())
            teil.rename(ziel)
        finally:
            teil.unlink(missing_ok=True)


def sicherungsordner() -> Path:
    return Path(os.environ.get("FEE_BACKUP_DIR", db.DB_PATH.parent / "sicherungen"))


def erstellen(mandate_dir: Path, passwort: str = "") -> dict:
    """Sicherung von Hand, immer lokal."""
    if passwort and not shutil.which("gpg"):
        raise SicherungsFehler("GnuPG (gpg) ist nicht installiert")
    if not sperre.acquire(blocking=False):
        raise Belegt("Gerade läuft eine Sicherung, oder ein Fall wird gelöscht. "
                     "Bitte später erneut versuchen.")
    try:
        ordner = sicherungsordner()
        ordner.mkdir(parents=True, exist_ok=True)
        ordner.chmod(0o700)
        aufraeumen()
        ziel = ordner / f"fee-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}.zip"
        with arbeitsordner() as td:
            fertig = bauen(td, mandate_dir, ordner, faktor=3 if passwort else 2)
            if passwort:
                fertig = _verschluesseln(fertig, passwort, td)
                ziel = ziel.with_name(ziel.name + ".gpg")
            _uebernehmen(fertig, ziel)
    finally:
        sperre.release()
    return {"ok": True, "datei": str(ziel), "bytes": ziel.stat().st_size,
            "verschluesselt": bool(passwort)}


# ---------------------------------------------------------------- Kommandozeile

def main(argumente: list | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m feeagent.sicherung",
                                description="Entschlüsselte Sicherung vollständig prüfen")
    p.add_argument("--pruefen", metavar="DATEI.zip", type=Path, required=True,
                   help="wird neben der Datei vorübergehend entpackt und danach wieder gelöscht")
    datei = p.parse_args(argumente).pruefen
    try:
        r = probe(datei)
    except SicherungsFehler as e:
        print(f"NICHT BESTANDEN: {e}", file=sys.stderr)
        return 1
    print(f"Prüfung bestanden. Erstellt: {r['erstellt']}, Dateien: {r['dateien']}, "
          f"Ordner: {r['ordner']}, Datenbankeinträge: {r['eintraege']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
