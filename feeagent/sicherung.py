"""FEE-Agent sicherung – Datenbank und Mandate als ZIP auf diesem Rechner.

Mit Passwort wird die ZIP per GnuPG (AES-256) verschlüsselt. Das Passwort wird
nie gespeichert – ohne Passwort ist die Sicherung verloren.
shortcut: liegt auf demselben Rechner; gegen Festplattenausfall extern kopieren.
"""
import filecmp
import os
import secrets
import shutil
import sqlite3
import subprocess
import tempfile
import time
import zipfile
from contextlib import closing
from pathlib import Path

from . import db


def _verschluesseln(quelle: Path, passwort: str, td: Path) -> Path:
    """Verschlüsseln und zur Kontrolle wieder entschlüsseln."""
    ziel, probe, home = td / "fertig.gpg", td / "probe.zip", td / "gpg"
    home.mkdir(mode=0o700)
    basis = ["gpg", "--batch", "--quiet", "--homedir", str(home), "--no-symkey-cache",
             "--pinentry-mode", "loopback", "--passphrase-fd", "0"]
    try:
        for args in (["--cipher-algo", "AES256", "--output", str(ziel),
                      "--symmetric", str(quelle)],
                     ["--output", str(probe), "--decrypt", str(ziel)]):
            r = subprocess.run(basis + args, input=passwort.encode() + b"\n",
                               capture_output=True, timeout=3600)
            if r.returncode != 0:
                raise RuntimeError("Verschlüsselung fehlgeschlagen")
    finally:
        subprocess.run(["gpgconf", "--homedir", str(home), "--kill", "all"],
                       capture_output=True, timeout=30)
    if not filecmp.cmp(quelle, probe, shallow=False):
        raise RuntimeError("Verschlüsselte Sicherung ist fehlerhaft und wurde verworfen")
    return ziel


def erstellen(mandate_dir: Path, passwort: str = "") -> dict:
    if passwort and not shutil.which("gpg"):
        raise RuntimeError("GnuPG (gpg) ist nicht installiert")
    ordner = Path(os.environ.get("FEE_BACKUP_DIR", db.DB_PATH.parent / "sicherungen"))
    ordner.mkdir(parents=True, exist_ok=True)
    ordner.chmod(0o700)
    ziel = ordner / f"fee-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}.zip"
    # Alles im privaten Temp-Ordner bauen: halbe Sicherungen bleiben nie liegen
    with tempfile.TemporaryDirectory(prefix=".fee_", dir=ordner) as td:
        kopie, fertig = Path(td) / "feeagent.db", Path(td) / "fertig.zip"
        with closing(db.conn()) as quelle, closing(sqlite3.connect(kopie)) as c:
            quelle.backup(c)  # konsistent, auch bei laufendem Betrieb
            # Nur in der Kopie: Wiederherstellen darf keine Cloud-Freigabe zurückbringen
            with c:
                c.execute("UPDATE ki_freigaben SET widerrufen_von='System', widerrufen_am=?, "
                          "grund='Sicherungskopie' WHERE widerrufen_am=''",
                          (time.strftime("%Y-%m-%d %H:%M:%S"),))
            if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("Datenbank ist beschädigt – keine Sicherung erstellt")
        with zipfile.ZipFile(fertig, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as z:
            z.write(kopie, "feeagent.db")
            for p in sorted(mandate_dir.rglob("*")):
                if p.is_symlink() or p.is_relative_to(ordner):
                    continue
                z.write(p, Path("mandate") / p.relative_to(mandate_dir))
        with zipfile.ZipFile(fertig) as z:
            if z.testzip():
                raise RuntimeError("Sicherung ist fehlerhaft und wurde verworfen")
        if passwort:
            fertig = _verschluesseln(fertig, passwort, Path(td))
            ziel = ziel.with_name(ziel.name + ".gpg")
        fertig.chmod(0o600)
        fertig.rename(ziel)
    return {"ok": True, "datei": str(ziel), "bytes": ziel.stat().st_size,
            "verschluesselt": bool(passwort)}
