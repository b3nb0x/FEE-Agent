"""Öffentlicher GnuPG-Schlüssel für automatische Sicherungen.

Der private Schlüssel ist nie auf diesem Rechner. Jeder Aufruf nutzt einen leeren
GNUPGHOME, ohne Schlüsselbund, Agent, Einstellungen des Nutzers und Netzwerk.
"""
import hashlib
import hmac
import io
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .sicherung import BLOCK, GPG_ZEIT, SicherungsFehler

MAX_TEXT = 100_000
CODE_GILT_S = 24 * 3600
CODE_VERSUCHE = 5
ZEICHEN = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # ohne leicht verwechselbare Zeichen


def vorhanden() -> bool:
    return shutil.which("gpg") is not None


def _befehl(home: Path, *args: str) -> dict:
    (home / "common.conf").touch()  # sonst könnte gpg einen Schlüsseldienst einrichten
    return {"args": [
        "gpg", "--no-options", "--homedir", str(home), "--batch", "--no-tty", "--quiet",
        "--no-autostart", "--disable-dirmngr", "--no-auto-key-locate",
        "--no-auto-key-retrieve", "--no-encrypt-to", *args],
        "env": {"PATH": "/usr/local/bin:/usr/bin:/bin", "LC_ALL": "C", "HOME": str(home)}}


def _gpg(home: Path, *args: str, zeit: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(**_befehl(home, *args), stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=zeit)


def pruefen(text: str) -> dict:
    """Genau ein gültiger öffentlicher Schlüssel: Fingerabdruck, Ablauf, Schlüssel-IDs.

    Ablauf ist 0 (kein Ablauf) oder der Zeitpunkt, ab dem niemand mehr dafür
    verschlüsseln kann.
    """
    if not vorhanden():
        raise SicherungsFehler("GnuPG (gpg) ist nicht installiert")
    if "PRIVATE KEY" in text.upper():
        raise SicherungsFehler("Das ist ein privater Schlüssel. Er darf nie auf diesen Rechner. "
                               "Bitte nur den öffentlichen Schlüssel einfügen.")
    text = text.strip()
    if len(text) > MAX_TEXT or not text.isascii() or text.count("-----BEGIN ") != 1 or \
            not re.fullmatch(r"-----BEGIN PGP PUBLIC KEY BLOCK-----.*"
                             r"-----END PGP PUBLIC KEY BLOCK-----", text, re.S):
        raise SicherungsFehler("Bitte genau einen öffentlichen Schlüssel im Textformat "
                               "einfügen (PGP PUBLIC KEY BLOCK).")
    with tempfile.TemporaryDirectory(prefix="fee-schluessel-") as td:
        datei = Path(td) / "schluessel.asc"
        datei.write_text(text + "\n", encoding="ascii")
        home = Path(td) / "gpg"
        home.mkdir(mode=0o700)
        r = _gpg(home, "--with-colons", "--fixed-list-mode", "--show-keys", str(datei))
    zeilen = [z.split(":") for z in r.stdout.decode("utf-8", "replace").splitlines()]
    arten = [z[0] for z in zeilen]
    if {"sec", "ssb"} & set(arten):  # auch, wenn nur die Überschrift „PUBLIC" sagt
        raise SicherungsFehler("Das ist ein privater Schlüssel. Er darf nie auf diesen Rechner.")
    if r.returncode or arten.count("pub") != 1:
        raise SicherungsFehler("Der Text muss genau einen gültigen öffentlichen Schlüssel "
                               "enthalten")
    return _auswerten(zeilen)


def _auswerten(zeilen: list) -> dict:
    jetzt = int(time.time())
    haupt = next(z for z in zeilen if z[0] == "pub")
    fingerabdruck = next((z[9] for z in zeilen if z[0] == "fpr"), "")
    if not re.fullmatch(r"[0-9A-F]{40}|[0-9A-F]{64}", fingerabdruck):
        raise SicherungsFehler("Der Schlüssel hat keinen gültigen Fingerabdruck")
    if any(z[0] in ("pub", "sub") and "r" in z[11] for z in zeilen):
        raise SicherungsFehler("Der Schlüssel enthält einen zusätzlichen Empfänger (ADSK)")

    def ablauf(z) -> int:
        return int(z[6] or 0)

    def nutzbar(z) -> bool:
        return z[1] not in ("r", "e", "d", "i") and (not ablauf(z) or ablauf(z) > jetzt)

    if haupt[1] == "r":
        raise SicherungsFehler("Der Schlüssel wurde widerrufen")
    if not nutzbar(haupt):
        raise SicherungsFehler("Der Schlüssel ist abgelaufen oder ungültig")
    empfaenger = [z for z in zeilen if z[0] in ("pub", "sub") and "e" in z[11] and nutzbar(z)]
    if not empfaenger:
        raise SicherungsFehler("Mit diesem Schlüssel lässt sich nicht (mehr) verschlüsseln")
    enden = [ablauf(z) for z in empfaenger]
    ende = 0 if 0 in enden else max(enden)
    return {"fingerabdruck": fingerabdruck,
            "ablauf": min(filter(None, (ende, ablauf(haupt))), default=0),
            "ids": [z[4] for z in empfaenger]}


def bestaetigt(text: str, fingerabdruck: str) -> dict:
    """pruefen() und zusätzlich der bestätigte Fingerabdruck."""
    schluessel = pruefen(text)
    if not hmac.compare_digest(schluessel["fingerabdruck"], fingerabdruck):
        raise SicherungsFehler("Der gespeicherte Schlüssel passt nicht zum bestätigten "
                               "Fingerabdruck")
    return schluessel


@contextmanager
def _empfaenger(text: str, fingerabdruck: str, ordner: Path | None):
    """Leerer GNUPGHOME und die Argumente, um nur für diesen Schlüssel zu verschlüsseln."""
    bestaetigt(text, fingerabdruck)
    with tempfile.TemporaryDirectory(prefix="schluessel-", dir=ordner) as td:
        datei = Path(td) / "schluessel.asc"
        datei.write_text(text.strip() + "\n", encoding="ascii")
        home = Path(td) / "gpg"
        home.mkdir(mode=0o700)
        # Vertrauen entsteht nur durch den bestätigten Fingerabdruck, nicht durch gpg
        yield home, ["--trust-model", "always", "--cipher-algo", "AES256",
                     "--compress-algo", "none", "--recipient-file", str(datei)]


def verschluesseln(text: str, fingerabdruck: str, quelle: Path, ziel: Path, *,
                   armor: bool = False) -> None:
    """Nur für genau diesen Schlüssel verschlüsseln und die Empfänger danach prüfen."""
    with _empfaenger(text, fingerabdruck, ziel.parent) as (home, args):
        r = _gpg(home, *args, *(["--armor"] if armor else []), "--output", str(ziel),
                 "--encrypt", str(quelle), zeit=GPG_ZEIT)
        if r.returncode or not ziel.is_file():
            raise SicherungsFehler("Verschlüsselung fehlgeschlagen")
    try:
        empfaenger_pruefen(text, fingerabdruck, ziel)
    except SicherungsFehler:
        ziel.unlink(missing_ok=True)
        raise


def strom_verschluesseln(text: str, fingerabdruck: str, schreiben, ausgabe) -> tuple:
    """schreiben(strom) direkt verschlüsseln, ohne Klartext auf der Platte: (SHA-256, Größe).

    Die fertige Datei muss der Aufrufer noch mit empfaenger_pruefen() prüfen.
    """
    h, groesse, fehler = hashlib.sha256(), 0, []

    def lesen():
        nonlocal groesse
        try:
            while block := p.stdout.read(BLOCK):
                ausgabe.write(block)
                h.update(block)
                groesse += len(block)
            ausgabe.flush()
        except BaseException as e:  # noqa: BLE001 – sonst wartete gpg für immer
            fehler.append(e)
            p.kill()

    with _empfaenger(text, fingerabdruck, None) as (home, args), subprocess.Popen(
            **_befehl(home, *args, "--encrypt"), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0) as p:
        leser = threading.Thread(target=lesen, daemon=True)
        leser.start()
        try:
            # Gepuffert: Ein einzelner Schreibaufruf in die Pipe kann unvollständig sein.
            # Kein with: Bei einem Fehler muss gpg enden, bevor die Pipe geschlossen wird.
            strom = io.BufferedWriter(p.stdin, BLOCK)
            schreiben(strom)
            strom.close()
        except BrokenPipeError:
            p.kill()  # Grund siehe unten
        except BaseException:
            p.kill()  # sonst sähe das abgebrochene Archiv vollständig aus
            raise
        finally:
            leser.join()
    if fehler:
        raise fehler[0]
    if p.returncode:
        raise SicherungsFehler("Verschlüsselung fehlgeschlagen")
    return h.hexdigest(), groesse


def empfaenger_pruefen(text: str, fingerabdruck: str, ziel: Path) -> None:
    """Ist die Datei nur für genau diesen Schlüssel verschlüsselt?"""
    schluessel = bestaetigt(text, fingerabdruck)
    with tempfile.TemporaryDirectory(prefix="fee-pruefung-") as td:
        home = Path(td)
        # Ohne privaten Schlüssel meldet gpg hier einen Fehler, listet die Pakete aber auf
        pakete = _gpg(home, "--list-only", "--list-packets", str(ziel),
                      zeit=GPG_ZEIT).stdout.decode("utf-8", "replace")
    ids = re.findall(r"^:pubkey enc packet:.* keyid ([0-9A-F]+)$", pakete, re.M)
    if len(ids) != 1 or ids[0] not in schluessel["ids"] or ":symkey enc packet:" in pakete \
            or not re.search(r"^:aead encrypted packet:|"  # beide mit Schutz vor Änderungen
                             r"^:encrypted data packet:\n(\t.*\n)*\tmdc_method: 2$", pakete, re.M):
        raise SicherungsFehler("Die Datei ist nicht nur für den bestätigten Schlüssel "
                               "verschlüsselt und wurde verworfen")


# ---------------------------------------------------------------- Kontrollcode

def _hash(code: str, fingerabdruck: str) -> str:
    sauber = re.sub(r"[\s-]", "", code).upper()
    return hashlib.sha256(f"{fingerabdruck}:{sauber}".encode()).hexdigest()


def code_erzeugen(text: str, fingerabdruck: str) -> tuple:
    """(verschlüsselte Nachricht, zu speichernde Angaben). Der Code selbst bleibt geheim."""
    zeichen = "".join(secrets.choice(ZEICHEN) for _ in range(20))
    code = "-".join(zeichen[i:i + 5] for i in range(0, 20, 5))
    with tempfile.TemporaryDirectory(prefix="fee-code-") as td:
        klar, ziel = Path(td) / "code.txt", Path(td) / "code.asc"
        klar.write_text(code + "\n", encoding="ascii")
        verschluesseln(text, fingerabdruck, klar, ziel, armor=True)
        nachricht = ziel.read_text(encoding="ascii")
    return nachricht, {"hash": _hash(code, fingerabdruck), "versuche": 0,
                       "bis": int(time.time()) + CODE_GILT_S}


def code_gueltig(code: dict | None) -> bool:
    # Obere Grenze: Eine zurückgestellte Uhr verlängert die Frist nicht
    return bool(code) and code["versuche"] < CODE_VERSUCHE and \
        0 < code["bis"] - time.time() <= CODE_GILT_S


def code_stimmt(code: dict, eingabe: str, fingerabdruck: str) -> bool:
    return hmac.compare_digest(code["hash"], _hash(eingabe, fingerabdruck))
