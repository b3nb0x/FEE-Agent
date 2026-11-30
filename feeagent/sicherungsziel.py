"""Ziel für automatische Sicherungen, z. B. ein NAS (FEE_BACKUP_EXTERN).

Der Zielordner wird einmal geöffnet. Alles Weitere läuft über diesen Deskriptor:
Verschwindet das NAS, landet nichts im leeren Einhängepunkt. Alle Aufrufe können
bei einem hängenden NAS blockieren und gehören deshalb nie in eine Web-Anfrage.
"""
import ctypes
import errno
import hashlib
import hmac
import os
import secrets
import stat
from contextlib import contextmanager
from pathlib import Path

from . import db
from .sicherung import BLOCK, RESERVE, SicherungsFehler, meldung

MARKE = ".fee-agent-ziel"
_NICHT_UNTERSTUETZT = (errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP, errno.ENOTSUP)
_LESEN = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_NEU = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC


def pfad() -> Path | None:
    """Nur aus der Umgebung, nie aus der Oberfläche."""
    wert = os.environ.get("FEE_BACKUP_EXTERN", "").strip()
    return Path(wert) if wert else None


def _geraete(mandate_dir: Path) -> set:
    return {os.stat(p).st_dev for p in (db.DB_PATH.parent, mandate_dir) if p.exists()}


class Ziel:
    """Geöffneter Zielordner. Nur über ziel_oeffnen() erzeugen."""

    def __init__(self, fd: int):
        self.fd = fd

    def _lesen(self, name: str) -> int:
        fd = os.open(name, _LESEN, dir_fd=self.fd)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            raise SicherungsFehler("Auf dem Sicherungsziel liegt etwas Unerwartetes")
        return fd

    def marke_pruefen(self, ziel_id: str) -> None:
        # Bewusst keine feste Gerätenummer: Sie kann nach jedem Einhängen anders sein
        try:
            with open(self._lesen(MARKE), "rb") as f:
                inhalt = f.read(200)
        except FileNotFoundError:
            inhalt = b""
        if not ziel_id or not hmac.compare_digest(inhalt.strip(), ziel_id.encode()):
            raise SicherungsFehler("Das Sicherungsziel ist nicht das eingerichtete "
                                   "(Kennung fehlt oder ist falsch). Ist das NAS eingehängt?")

    def marke_anlegen(self) -> str:
        ziel_id = secrets.token_hex(16)
        try:
            fd = os.open(MARKE, _NEU, 0o600, dir_fd=self.fd)
        except FileExistsError:
            raise SicherungsFehler(
                f"Dieses Ziel hat schon eine Kennung ({MARKE}). Nur löschen, wenn keine andere "
                "Installation dieses Ziel nutzt. Siehe docs/SICHERUNG.md.") from None
        try:
            with open(fd, "wb") as f:
                f.write(ziel_id.encode())
                f.flush()
                os.fsync(fd)
            self._ordner_sichern()
            self.marke_pruefen(ziel_id)
        except BaseException:
            os.unlink(MARKE, dir_fd=self.fd)
            raise
        return ziel_id

    def marke_entfernen(self) -> None:
        self._entfernen(MARKE)

    def _ordner_sichern(self) -> None:
        try:
            os.fsync(self.fd)
        except OSError as e:
            if e.errno not in _NICHT_UNTERSTUETZT:
                raise

    def summe(self, name: str) -> tuple | None:
        """(SHA-256, Größe, Inode), neu vom Ziel gelesen; None, wenn die Datei fehlt."""
        try:
            fd = self._lesen(name)
        except FileNotFoundError:
            return None
        with open(fd, "rb") as f:
            # Möglichst vom Gerät lesen statt aus dem Zwischenspeicher dieses Rechners
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
            h = hashlib.sha256()
            while block := f.read(BLOCK):
                h.update(block)
            st = os.fstat(fd)
            return h.hexdigest(), st.st_size, st.st_ino

    def ablegen(self, quelle: Path, name: str, sha256: str) -> None:
        """Verschlüsselte Datei kopieren, neu lesen, vergleichen und erst dann benennen."""
        groesse = quelle.stat().st_size
        v = os.fstatvfs(self.fd)
        if v.f_blocks and v.f_bavail * v.f_frsize < groesse + RESERVE:
            raise SicherungsFehler("Zu wenig freier Speicher auf dem Sicherungsziel")
        teil = f".{name}.part"
        fd = os.open(teil, _NEU, 0o600, dir_fd=self.fd)
        try:
            with open(fd, "wb") as z, open(quelle, "rb") as f:
                while block := f.read(BLOCK):
                    z.write(block)
                z.flush()
                os.fsync(fd)
            if (self.summe(teil) or ())[:2] != (sha256, groesse):
                raise SicherungsFehler("Die Kopie auf dem Sicherungsziel ist fehlerhaft")
            self._umbenennen(teil, name)
        except BaseException:
            self._entfernen(teil, still=True)
            raise
        self._ordner_sichern()

    def _umbenennen(self, alt: str, neu: str) -> None:
        """Umbenennen, ohne je eine vorhandene Datei zu ersetzen.

        NFS kennt RENAME_NOREPLACE nicht, dafür link(). Bei CIFS ist es oft umgekehrt.
        Kann das Ziel beides nicht, schlägt die Sicherung fehl.
        """
        libc = ctypes.CDLL(None, use_errno=True)
        fehler = errno.ENOSYS
        if hasattr(libc, "renameat2"):
            if not libc.renameat2(self.fd, os.fsencode(alt), self.fd, os.fsencode(neu), 1):
                return
            fehler = ctypes.get_errno()
        if fehler not in _NICHT_UNTERSTUETZT:
            raise OSError(fehler, os.strerror(fehler))
        try:
            os.link(alt, neu, src_dir_fd=self.fd, dst_dir_fd=self.fd, follow_symlinks=False)
        except OSError as e:
            if e.errno in (*_NICHT_UNTERSTUETZT, errno.EPERM):
                raise SicherungsFehler("Das Sicherungsziel kann Dateien nicht sicher "
                                       "umbenennen, ohne andere zu ersetzen") from None
            raise
        self._entfernen(alt)

    def _entfernen(self, name: str, still: bool = False) -> None:
        try:
            os.unlink(name, dir_fd=self.fd)
        except FileNotFoundError:
            pass
        except OSError:
            if not still:  # sonst verdeckte dieser Fehler den eigentlichen
                raise

    def rest_entfernen(self, name: str) -> None:
        """Unfertige Kopie eines eigenen Laufs. Ihr Name steht in der Datenbank."""
        self._entfernen(f".{name}.part")

    def loeschen(self, name: str, sha256: str) -> bool:
        """Löschen, wenn der Inhalt stimmt. False = die Datei fehlte schon."""
        ist = self.summe(name)
        if ist is None:
            return False
        if ist[0] != sha256 or os.stat(
                name, dir_fd=self.fd, follow_symlinks=False).st_ino != ist[2]:
            raise SicherungsFehler("Eine ältere Sicherung wurde verändert und nicht gelöscht")
        os.unlink(name, dir_fd=self.fd)
        self._ordner_sichern()
        if self.summe(name) is not None:
            raise SicherungsFehler("Eine ältere Sicherung ließ sich nicht löschen")
        return True

    def namen(self) -> set:
        return set(os.listdir(self.fd))


@contextmanager
def ziel_oeffnen(mandate_dir: Path):
    """Vorhandenen Ordner ohne Verknüpfungen öffnen. Er wird nie angelegt."""
    ziel = pfad()
    if ziel is None:
        raise SicherungsFehler("FEE_BACKUP_EXTERN ist nicht gesetzt")
    if not ziel.is_absolute() or ".." in ziel.parts:
        raise SicherungsFehler("FEE_BACKUP_EXTERN muss ein vollständiger Pfad ohne „..“ sein")
    if ziel.is_relative_to(os.path.realpath(mandate_dir)):
        # Sonst würde jede Sicherung alle früheren mitsichern
        raise SicherungsFehler("Das Sicherungsziel darf nicht im Fallordner liegen")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open("/", flags)
    try:
        for teil in ziel.parts[1:]:
            try:
                neu = os.open(teil, flags, dir_fd=fd)
            except OSError as e:
                raise SicherungsFehler("Das Sicherungsziel ist nicht erreichbar oder sein Pfad "
                                       f"enthält eine Verknüpfung. {meldung(e)}") from None
            os.close(fd)
            fd = neu
        if os.fstat(fd).st_dev in _geraete(mandate_dir):
            raise SicherungsFehler("Das Sicherungsziel liegt auf demselben Datenträger wie die "
                                   "Daten. Ist das NAS eingehängt?")
        yield Ziel(fd)
    finally:
        os.close(fd)
