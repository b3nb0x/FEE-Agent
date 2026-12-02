"""Gesamtsicherung der Docker-Installation: schreiben, prüfen und wiederherstellen.

docker/sichern.sh und docker/wiederherstellen.sh starten dieses Modul in Hilfscontainern
ohne Netz. Das Archiv ist ein TAR: erst die Daten, am Ende manifest.json. Beim Schreiben
stehen alle Dienste still. Beim Lesen ist nichts darin vertrauenswürdig.

Auf dem Schlüsselgerät prüfen (ohne Docker und FastAPI):
    python3 -m feeagent.gesamtsicherung pruefen DATEI.tar
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import sqlite3
import stat
import sys
import tarfile
import tempfile
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

from . import db, schema, schluessel, sicherung
from .sicherung import BLOCK, MAX_MANIFEST, RESERVE, SicherungsFehler, meldung
from .sicherungsziel import ziel_oeffnen

FORMAT = 1
MANIFEST = "manifest.json"
PAPERLESS = ("paperless-daten", "paperless-dokumente", "valkey-daten")
VOLUMES = ("fee-daten", *PAPERLESS)
TEILE = (*VOLUMES, "geheimnisse")  # dazu die Datei env
FEE_DB = "fee-daten/config/feeagent.db"
PAPERLESS_DB = "paperless-daten/db.sqlite3"
ZUGANG = "geheimnisse/fee-agent"
STAND = f"{ZUGANG}/gesamtsicherung.json"
# Nie im Archiv: Arbeitsordner, neu aufbaubare SQLite-Dateien und der Zeitpunkt der letzten
# Sicherung. Er würde nach einer Wiederherstellung eine Sicherung melden, die es hier nicht gibt.
AUSGENOMMEN = {"fee-daten/config/sicherung-arbeit", f"{FEE_DB}-shm", f"{PAPERLESS_DB}-shm", STAND}
GELOESCHT = "fee-daten/mandate/_archiv/.geloescht-"  # Reste endgültig gelöschter Fälle

# Feste Orte in den Hilfscontainern
QUELLE, ARBEIT, ZIEL = Path("/quelle"), Path("/arbeit"), Path("/ziel")
ZIELMARKE = ".fee-gesamtsicherung"
# So benennt docker/sichern.sh fertige, auf dem Ziel neu gelesene Sicherungen
NAME = re.compile(r"fee-gesamt-(\d{8}-\d{6})-[0-9a-f]{8}\.tar\.gpg")
BEHALTEN = 3  # die neuesten bleiben immer, egal wie alt
# Solange diese Datei in einem Volume liegt, gehört es root und kein Dienst kann es öffnen
MARKE = ".wiederherstellung-unvollstaendig"


# ---------------------------------------------------------------- Schreiben

def _eintraege(wurzel: Path):
    """(Name, Pfad, lstat) für alles, was gesichert wird. Unlesbares ist ein Fehler."""
    def ordner(name: str):
        for p in sorted((wurzel / name).iterdir()):
            unter = f"{name}/{p.name}"
            st = p.lstat()
            if unter in AUSGENOMMEN or unter.startswith(GELOESCHT) or stat.S_ISLNK(st.st_mode):
                continue
            if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                raise SicherungsFehler("In den Daten liegt eine Sonderdatei (z. B. Socket oder "
                                       "Pipe). Bitte entfernen.")
            yield unter, p, st
            if stat.S_ISDIR(st.st_mode):
                yield from ordner(unter)

    yield "env", wurzel / "env", (wurzel / "env").lstat()
    for teil in TEILE:
        if (wurzel / teil).is_dir():
            yield teil, wurzel / teil, (wurzel / teil).lstat()
            yield from ordner(teil)


class _Leser:
    """Bildet beim Lesen die Prüfsumme."""

    def __init__(self, f):
        self.f, self.h = f, hashlib.sha256()

    def read(self, n: int) -> bytes:
        daten = self.f.read(n)
        self.h.update(daten)
        return daten


def _modus(ordner: bool) -> int:
    """Sticky und setgid nur bei Ordnern (Valkey nutzt 1777), setuid nie."""
    return 0o3777 if ordner else 0o777


def _angaben(info: tarfile.TarInfo, summe: str | None) -> dict:
    d = {"modus": info.mode, "uid": info.uid, "gid": info.gid, "zeit": int(info.mtime)}
    return d if summe is None else {**d, "bytes": info.size, "sha256": summe}


def schreiben(wurzel: Path, strom, angaben: dict) -> None:
    """Archiv als Datenstrom schreiben. Die Dienste stehen still."""
    manifest = {"format": FORMAT, "art": "gesamtsicherung",
                "erstellt": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **angaben, "eintraege": {}}
    with tarfile.open(fileobj=strom, mode="w|", format=tarfile.PAX_FORMAT,
                      errors="surrogateescape", copybufsize=BLOCK) as tar:
        for name, pfad, st in _eintraege(wurzel):
            info = tarfile.TarInfo(name)
            info.mode, info.uid, info.gid = st.st_mode & _modus(stat.S_ISDIR(st.st_mode)), \
                st.st_uid, st.st_gid
            info.mtime = int(st.st_mtime)
            if stat.S_ISDIR(st.st_mode):
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
                manifest["eintraege"][name] = _angaben(info, None)
                continue
            info.size = st.st_size
            with open(os.open(pfad, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
                leser = _Leser(f)
                tar.addfile(info, leser)
                if sicherung._stand(st) != sicherung._stand(os.fstat(f.fileno())):
                    raise SicherungsFehler("Eine Datei wurde während der Sicherung geändert")
            manifest["eintraege"][name] = _angaben(info, leser.h.hexdigest())
        daten = json.dumps(manifest).encode()
        if len(daten) > MAX_MANIFEST:
            raise SicherungsFehler("Das Inhaltsverzeichnis ist zu groß")
        info = tarfile.TarInfo(MANIFEST)
        info.size, info.mode = len(daten), 0o600
        with tempfile.TemporaryFile() as f:
            f.write(daten)
            f.seek(0)
            tar.addfile(info, f)


def _nur_lesen(pfad: Path) -> sqlite3.Connection:
    """Datenbank öffnen, auch in einem schreibgeschützten Volume.

    Ohne WAL-Datei braucht SQLite dort immutable. Mit WAL liest es sie samt vorhandener
    -shm mit. Das ist nur bei stehenden Diensten richtig, sonst ist der Ordner beschreibbar.
    """
    wal = Path(f"{pfad}-wal")
    fest = os.statvfs(pfad).f_flag & os.ST_RDONLY and not (wal.exists() and wal.stat().st_size)
    return sqlite3.connect(f"file:{quote(str(pfad))}?mode=ro{'&immutable=1' if fest else ''}",
                           uri=True, timeout=5)


def _datenbank_pruefen(c: sqlite3.Connection, name: str) -> None:
    tabelle = "documents_document" if name == PAPERLESS_DB else "settings"
    dienst = "Paperless" if name == PAPERLESS_DB else "FEE-Agent"
    try:
        c.execute(f"SELECT 1 FROM {tabelle} LIMIT 1").fetchone()
        gut = c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    except sqlite3.Error:
        gut = False
    if not gut:
        raise SicherungsFehler(f"Die Datenbank von {dienst} ist beschädigt oder nicht lesbar")


def schluessel_lesen(datenbank: Path) -> dict:
    """Der in FEE-Agent mit dem Kontrollcode bestätigte und noch gültige Schlüssel."""
    try:
        with closing(_nur_lesen(datenbank)) as c:
            cfg = db._json_wert(c, "autosicherung", db._AUTOSICHERUNG)
    except (OSError, sqlite3.Error, ValueError):
        raise SicherungsFehler("Die Datenbank von FEE-Agent ist nicht lesbar") from None
    if not cfg["schluessel"] or not cfg["bestaetigt_am"]:
        raise SicherungsFehler("In FEE-Agent ist kein bestätigter Schlüssel eingerichtet "
                               "(docs/SICHERUNG.md, Abschnitte 3 und 4, Schritte 2 und 3)")
    schluessel.bestaetigt(cfg["schluessel"], cfg["fingerabdruck"])
    return {k: cfg[k] for k in ("schluessel", "fingerabdruck")}


def _arbeit_schluessel() -> dict:
    return json.loads((ARBEIT / "schluessel.json").read_text(encoding="utf-8"))


def sichern(version: str, abbilder: str) -> str:
    """Verschlüsseltes Archiv nach stdout. Liefert Prüfsumme und Größe."""
    k = _arbeit_schluessel()
    if schluessel_lesen(QUELLE / FEE_DB) != k:
        raise SicherungsFehler("Der Schlüssel wurde gerade geändert. Bitte erneut sichern.")
    for name in (FEE_DB, PAPERLESS_DB):
        if (QUELLE / name).parent.is_dir():
            try:
                with closing(_nur_lesen(QUELLE / name)) as c:
                    _datenbank_pruefen(c, name)
            except OSError:
                raise SicherungsFehler(f"Die Datenbank {Path(name).name} fehlt") from None
    angaben = {"version": version, "abbilder": abbilder.split()}
    summe, laenge = schluessel.strom_verschluesseln(
        k["schluessel"], k["fingerabdruck"],
        lambda strom: schreiben(QUELLE, strom, angaben), sys.stdout.buffer)
    return f"{summe} {laenge}"


def groesse() -> int:
    """Datenmenge im laufenden Betrieb schätzen. Dateien dürfen dabei verschwinden."""
    summe = 0
    for oben, _, dateien in os.walk(QUELLE):
        for name in dateien:
            try:
                summe += (Path(oben) / name).lstat().st_size + 2048
            except FileNotFoundError:
                pass
    return summe


# ---------------------------------------------------------------- Ziel

def _ziel():
    """Dieselben Regeln wie bei der Automatik: anderer Datenträger, keine Verknüpfungen."""
    db.DB_PATH = QUELLE / FEE_DB
    os.environ["FEE_BACKUP_EXTERN"] = str(ZIEL)
    return ziel_oeffnen(ARBEIT)  # auch nicht auf demselben Datenträger wie der Arbeitsordner


def _zielmarke(ziel) -> None:
    if ZIELMARKE not in ziel.namen():
        raise SicherungsFehler(f"Im Zielordner fehlt die Datei {ZIELMARKE}. Ist das NAS "
                               "eingehängt? Einrichten: docs/SICHERUNG.md, Abschnitt 11")


def ziel_pruefen(noetig: int) -> None:
    """Vor dem Anhalten der Dienste: Ziel und Speicherplatz."""
    with _ziel() as ziel:
        _zielmarke(ziel)
        if not os.access(ZIEL, os.W_OK | os.X_OK):
            raise SicherungsFehler("Benutzer 1000 darf nicht in den Zielordner schreiben")
        v = os.fstatvfs(ziel.fd)
        if v.f_blocks and v.f_bavail * v.f_frsize < noetig + RESERVE:
            raise SicherungsFehler("Zu wenig freier Speicher auf dem Sicherungsziel "
                                   f"(nötig sind etwa {(noetig + RESERVE) // BLOCK} MB)")
    if shutil.disk_usage(ARBEIT).free < noetig + RESERVE:
        raise SicherungsFehler("Zu wenig freier Speicher auf diesem Gerät "
                               f"(nötig sind etwa {(noetig + RESERVE) // BLOCK} MB)")


def ablegen(name: str, summe: str, laenge: int) -> None:
    """Fertige Datei prüfen und aufs Ziel kopieren. Die Dienste laufen schon wieder."""
    datei = ARBEIT / "archiv.gpg"
    with open(datei, "rb") as f:
        if datei.stat().st_size != laenge or \
                hashlib.file_digest(f, "sha256").hexdigest() != summe:
            raise SicherungsFehler("Die verschlüsselte Datei ist unvollständig")
    k = _arbeit_schluessel()
    schluessel.empfaenger_pruefen(k["schluessel"], k["fingerabdruck"], datei)
    with _ziel() as ziel:
        _zielmarke(ziel)
        ziel.ablegen(datei, name, summe)


def aufraeumen(tage: int, jetzt: float | None = None) -> int:
    """Nach einer gelungenen Sicherung: ältere als `tage` löschen. Andere Dateien nie."""
    if tage < 1:
        raise SicherungsFehler("Die Aufbewahrung muss mindestens 1 Tag sein")
    grenze = (time.time() if jetzt is None else jetzt) - tage * 86400
    with _ziel() as ziel:
        _zielmarke(ziel)
        # Der Name beginnt mit dem Zeitpunkt, die Sortierung ist also zeitlich
        alle = sorted((n for n in ziel.namen() if NAME.fullmatch(n) and stat.S_ISREG(
            os.stat(n, dir_fd=ziel.fd, follow_symlinks=False).st_mode)), reverse=True)
        weg = [n for n in alle[BEHALTEN:] if time.mktime(time.strptime(
            NAME.fullmatch(n)[1], "%Y%m%d-%H%M%S")) < grenze]
        for n in weg:
            os.unlink(n, dir_fd=ziel.fd)
        ziel._ordner_sichern()
    return len(weg)


# ---------------------------------------------------------------- Lesen

def lesen(strom, ablage) -> dict:
    """Archiv vollständig prüfen. ablage(Name) liefert, wohin ein Eintrag kommt, oder None.

    Geschrieben wird nur in leere Ordner und ohne Verknüpfungen, Rechte und Eigentümer folgen
    erst danach. Bei einem Fehler darf nichts davon benutzt werden.
    """
    gefunden, manifest = {}, None
    try:
        with tarfile.open(fileobj=strom, mode="r|", errors="surrogateescape") as tar:
            for info in tar:
                if manifest is not None:
                    raise SicherungsFehler("Nach dem Inhaltsverzeichnis folgen weitere Daten")
                if info.name == MANIFEST:
                    if info.type != tarfile.REGTYPE or info.size > MAX_MANIFEST:
                        raise SicherungsFehler("Das Inhaltsverzeichnis ist ungültig")
                    manifest = tar.extractfile(info).read()
                    continue
                _eintrag_pruefen(info, gefunden)
                gefunden[info.name] = _angaben(info, _ablegen(tar, info, ablage(info.name)))
    except (tarfile.TarError, EOFError, ValueError, TypeError):
        raise SicherungsFehler("Das Archiv ist beschädigt oder unvollständig") from None
    return _manifest_pruefen(manifest, gefunden)


def _eintrag_pruefen(info: tarfile.TarInfo, gefunden: dict) -> None:
    sicherung._name_pruefen(info.name)
    if info.type not in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE) or info.issparse():
        raise SicherungsFehler("Das Archiv enthält Verknüpfungen oder Sonderdateien")
    if info.name in gefunden:
        raise SicherungsFehler("Das Archiv enthält doppelte Dateinamen")
    if info.mode & ~_modus(info.isdir()) or info.uid < 0 or info.gid < 0 or info.size < 0:
        raise SicherungsFehler("Das Archiv enthält unzulässige Rechte")
    teil, _, rest = info.name.rpartition("/")
    if teil:  # der Ordner muss schon da sein, sonst gäbe es keine Rechte dafür
        gut = "bytes" not in gefunden.get(teil, {"bytes": 0})
    else:
        gut = rest in TEILE if info.isdir() else rest == "env"
    if not gut or info.name in AUSGENOMMEN:
        raise SicherungsFehler("Das Archiv enthält etwas Unerwartetes")


def _ablegen(tar: tarfile.TarFile, info: tarfile.TarInfo, ziel: Path | None) -> str | None:
    if info.isdir():
        if ziel is not None:
            ziel.mkdir(mode=0o700)
        return None
    leser = _Leser(tar.extractfile(info))
    fd = os.open(os.devnull if ziel is None else ziel, os.O_WRONLY | os.O_NOFOLLOW | (
        0 if ziel is None else os.O_CREAT | os.O_EXCL), 0o600)
    with open(fd, "wb") as f:
        shutil.copyfileobj(leser, f, BLOCK)
    return leser.h.hexdigest()


def _manifest_pruefen(roh: bytes | None, gefunden: dict) -> dict:
    if roh is None:
        raise SicherungsFehler("Das Archiv ist unvollständig: Das Inhaltsverzeichnis fehlt")
    try:
        manifest = json.loads(roh)
        kopf = (manifest["format"], manifest["art"])
        erstellt, eintraege = manifest["erstellt"], manifest["eintraege"]
    except (ValueError, KeyError, TypeError, RecursionError):
        raise SicherungsFehler("Das Inhaltsverzeichnis ist ungültig") from None
    if kopf != (FORMAT, "gesamtsicherung"):
        raise SicherungsFehler("Dieses Sicherungsformat ist unbekannt")
    if eintraege != gefunden:
        raise SicherungsFehler("Inhalt und Inhaltsverzeichnis stimmen nicht überein")
    paperless = [t in gefunden for t in PAPERLESS]
    noetig = {"env", "fee-daten", "geheimnisse", FEE_DB} | ({PAPERLESS_DB} if any(paperless)
                                                            else set())
    if not noetig <= gefunden.keys() or any(paperless) != all(paperless):
        raise SicherungsFehler("In der Sicherung fehlen Teile")
    def text(wert) -> str:
        return "".join(z for z in str(wert)[:60] if z.isprintable())

    return {"erstellt": text(erstellt), "version": text(manifest.get("version")),
            "summe": hashlib.sha256(roh).hexdigest(), "paperless": all(paperless),
            "eintraege": gefunden,
            "bytes": sum(e.get("bytes", 0) + 4096 for e in gefunden.values())}


def pruefen(strom, arbeit: Path, einrichtung: Path | None = None, probe: bool = True) -> dict:
    """Alles prüfen, auch beide Datenbanken. Dafür kommen nur sie kurz nach arbeit.

    Mit einrichtung landen geheimnisse/ und env dort, bei einer Probe ohne den Zugang zu
    Paperless.
    """
    datenbanken = {n + e for n in (FEE_DB, PAPERLESS_DB) for e in ("", "-wal")}
    with tempfile.TemporaryDirectory(prefix="pruefung-", dir=arbeit) as td:
        def ablage(name: str) -> Path | None:
            if name in datenbanken:
                return Path(td) / Path(name).name
            if einrichtung and name.split("/")[0] in ("geheimnisse", "env") and not (
                    probe and name.startswith(ZUGANG + "/")):
                return einrichtung / name
            return None

        ergebnis = lesen(strom, ablage)
        for name in (FEE_DB, PAPERLESS_DB):
            if name in ergebnis["eintraege"]:
                with closing(sqlite3.connect(Path(td) / Path(name).name)) as c:
                    _datenbank_pruefen(c, name)
    return ergebnis


# ---------------------------------------------------------------- Übernehmen

def fee_anhalten(datenbank: Path) -> None:
    """Derselbe Zustand wie in einer Kopie aus der FEE-Sicherung, auch bei älteren Versionen."""
    with closing(sqlite3.connect(datenbank)) as c:
        schema.anlegen(c)  # älteren Datenbanken fehlt sonst z. B. ki_freigaben
        sicherung.anhalten(c)
        # Nachlesen, wie FEE-Agent liest: Das Archiv ist nicht vertrauenswürdig
        paperless = db._json_wert(c, "paperless", db._PAPERLESS)
        auto = db._json_wert(c, "autosicherung", db._AUTOSICHERUNG)
        if paperless["aktiv"] or (paperless["zugang"] and paperless["angehalten"] is not True) \
                or auto["aktiv"] or c.execute("SELECT COUNT(*) FROM ki_freigaben "
                                              "WHERE widerrufen_am=''").fetchone()[0]:
            raise SicherungsFehler("Die Datenbank von FEE-Agent ließ sich nicht anhalten")
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def uebernehmen(strom, wurzel: Path, modus: str, summe: str, noetig: int) -> None:
    """In neue, leere Volumes entpacken. Sie bleiben gesperrt, bis freigeben() läuft.

    Eine Probe bekommt valkey-daten nicht: Darin könnten wartende Aufgaben stehen.
    """
    volumes = [v for v in VOLUMES if (wurzel / v).is_dir()]
    if any(any((wurzel / v).iterdir()) for v in volumes):
        raise SicherungsFehler("In einem Volume liegen schon Daten")
    if shutil.disk_usage(wurzel / "fee-daten").free < noetig + RESERVE:
        raise SicherungsFehler("Zu wenig freier Speicher für die Docker-Volumes "
                               f"(nötig sind etwa {(noetig + RESERVE) // BLOCK} MB)")
    for v in volumes:
        (wurzel / v / MARKE).touch(mode=0o600)
        (wurzel / v).chmod(0o700)

    def ablage(name: str) -> Path | None:
        teil, _, rest = name.partition("/")
        if not rest or teil not in VOLUMES or (modus == "probe" and teil == "valkey-daten"):
            return None
        return wurzel / name

    ergebnis = lesen(strom, ablage)
    if ergebnis["summe"] != summe:
        raise SicherungsFehler("Das Archiv wurde seit der Prüfung verändert")
    fee_anhalten(wurzel / FEE_DB)
    # Tiefstes zuerst und der Eigentümer zuletzt: So reicht CAP_CHOWN
    for name in sorted(ergebnis["eintraege"], key=lambda n: n.count("/"), reverse=True):
        p = ablage(name)
        if p and p.exists():  # die WAL-Datei von FEE-Agent ist schon eingearbeitet
            _rechte(p, ergebnis["eintraege"][name])
    for v in volumes:
        (wurzel / v / MARKE).write_text(json.dumps(ergebnis["eintraege"][v]))
    os.sync()


def _rechte(p: Path, e: dict) -> None:
    p.chmod(e["modus"])
    os.utime(p, (e["zeit"], e["zeit"]))
    os.chown(p, e["uid"], e["gid"])


def freigeben(wurzel: Path) -> None:
    """Letzter Schritt: Die Dienste können die Volumes erst jetzt öffnen."""
    try:
        rechte = {v: json.loads((wurzel / v / MARKE).read_text())
                  for v in reversed(VOLUMES) if (wurzel / v).is_dir()}
    except (OSError, ValueError):
        raise SicherungsFehler("Die Wiederherstellung ist nicht vollständig") from None
    for v, e in rechte.items():
        (wurzel / v / MARKE).unlink()
        _rechte(wurzel / v, e)
    os.sync()


# ---------------------------------------------------------------- Statusseite

def letzte() -> dict:
    """Zeitpunkte laut docker/sichern.sh und docker/offline-kopie.sh, 0 = keiner bekannt.

    zeit: letzte gelungene Gesamtsicherung, fehler: letzter Lauf mit Fehler,
    offline: letzte geprüfte Offline-Kopie.
    """
    try:
        with open(os.open(os.environ.get("FEE_GESAMTSICHERUNG", ""), os.O_RDONLY | os.O_NOFOLLOW
                          | os.O_NONBLOCK | os.O_CLOEXEC), "rb") as f:
            d = json.loads(f.read(200)) if stat.S_ISREG(os.fstat(f.fileno()).st_mode) else None
    except (OSError, ValueError, RecursionError):
        d = None
    if not (isinstance(d, dict) and d.get("format") == FORMAT):
        d = {}
    return {k: w if type(w := d.get(k)) is int and 0 < w <= time.time() + 60 else 0
            for k in ("zeit", "fehler", "offline")}


# ---------------------------------------------------------------- Kommandozeile

def _pruefen(werte: argparse.Namespace) -> str:
    """Von Hand: pruefen DATEI. Beim Wiederherstellen: pruefen - probe|ernstfall."""
    if werte.werte[0] == "-":
        r = pruefen(sys.stdin.buffer, ARBEIT, ARBEIT / "einrichtung", werte.werte[1] != "ernstfall")
        print(f"Prüfung bestanden. Erstellt: {r['erstellt']}, Version: {r['version']}, "
              f"Einträge: {len(r['eintraege'])}", file=sys.stderr)
        return f"{r['summe']} {r['bytes']} {'mit' if r['paperless'] else 'ohne'}"
    datei = Path(werte.werte[0])
    with open(datei, "rb") as f:
        r = pruefen(f, datei.parent)
    return (f"Prüfung bestanden. Erstellt: {r['erstellt']}, Version: {r['version']}, "
            f"Einträge: {len(r['eintraege'])}, Paperless: {'ja' if r['paperless'] else 'nein'}")


BEFEHLE = {
    "pruefen": _pruefen,
    "schluessel": lambda a: json.dumps(schluessel_lesen(Path(a.werte[0]))),
    "groesse": lambda a: groesse(),
    "ziel": lambda a: ziel_pruefen(int(a.werte[0])),
    "sichern": lambda a: sichern(*a.werte),
    "ablegen": lambda a: ablegen(a.werte[0], a.werte[1], int(a.werte[2])),
    "uebernehmen": lambda a: uebernehmen(sys.stdin.buffer, ZIEL, a.werte[0], a.werte[1],
                                         int(a.werte[2])),
    "freigeben": lambda a: freigeben(ZIEL),
    "aufraeumen": lambda a: aufraeumen(int(a.werte[0])),
}


def main(argumente: list | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="python3 -m feeagent.gesamtsicherung",
        description="Von Hand nur: pruefen DATEI.tar (entschlüsselte Gesamtsicherung prüfen). "
                    "Alles andere starten docker/sichern.sh und docker/wiederherstellen.sh.")
    p.add_argument("befehl", choices=BEFEHLE)
    p.add_argument("werte", nargs="*")
    a = p.parse_args(argumente)
    # Als erster Prozess im Container beachtet Python SIGTERM sonst gar nicht
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        ausgabe = BEFEHLE[a.befehl](a)
    except Exception as e:  # noqa: BLE001 – meldung() verrät keine Namen oder Inhalte
        print(f"Fehler: {meldung(e)}", file=sys.stderr)
        return 1
    if ausgabe is not None:
        # Bei „sichern“ geht das Archiv nach stdout
        print(ausgabe, file=sys.stderr if a.befehl == "sichern" else sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
