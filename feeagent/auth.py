"""FEE-Agent auth – Anmeldung mit eigenen Konten, Sitzungen, Rollen.

Nutzer, Rollen und Passwort-Hashes liegen in der SQLite-DB (feeagent/db.py). Den ersten
Admin legt nur der Befehl feeagent.konto auf dem Server an. Weitere Konten (admin | nutzer)
legt ein Admin in der GUI an.
"""
import hashlib
import hmac
import re
import secrets
import threading
import time
import unicodedata

from . import db

# Jede Sitzung merkt sich den Hash, mit dem sie entstand. Er ist dank Salt bei jedem neuen
# Passwort anders. So endet sie auch, wenn ein anderer Prozess das Passwort ändert.
SESSIONS: dict = {}  # token -> {"user", "hash", "bis"}
SITZUNG_S = 12 * 3600
_lock = threading.Lock()
# IP, (IP, Hash des Namens) oder (Nutzer,) -> (Versuche ohne Erfolg, gesperrt bis)
_fehlversuche: dict = {}
MAX_FEHL = 5
SPERRE_S = 300

# ---------------------------------------------------------------- Passwörter

SCRYPT = (2**17, 8, 1)  # n, r, p nach OWASP, rund 128 MB je Berechnung
_rechnen = threading.Semaphore(2)  # höchstens rund 256 MB gleichzeitig
MIN_PASSWORT, MAX_PASSWORT = 12, 128
ZEICHEN = "abcdefghjkmnpqrstuvwxyz23456789"  # ohne leicht verwechselbare


class PasswortFehler(ValueError):
    """Meldung für den Nutzer. Enthält nie ein Passwort."""


def _normal(passwort: str) -> str:
    """Umlaute können je nach Gerät als ein oder zwei Zeichen ankommen."""
    return unicodedata.normalize("NFC", passwort)


def _scrypt(passwort: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    with _rechnen:
        return hashlib.scrypt(_normal(passwort).encode("utf-8", "surrogatepass"), salt=salt,
                              n=n, r=r, p=p, maxmem=128 * r * (n + p + 2), dklen=32)


def passwort_hash(passwort: str) -> str:
    salt = secrets.token_bytes(16)
    return "$".join(("scrypt", *map(str, SCRYPT), salt.hex(),
                     _scrypt(passwort, salt, *SCRYPT).hex()))


def _passwort_ok(passwort: str, gespeichert: str | None) -> bool:
    """Ohne gespeicherten Hash gleich lange rechnen: Die Dauer verrät so kein Konto."""
    leer = "$".join(("scrypt", *map(str, SCRYPT), "00" * 16, "00" * 32))
    _, n, r, p, salt, soll = (gespeichert or leer).split("$")
    ist = _scrypt(passwort, bytes.fromhex(salt), int(n), int(r), int(p))
    return hmac.compare_digest(ist, bytes.fromhex(soll)) and gespeichert is not None


def passwort_pruefen(neu: str) -> None:
    if not MIN_PASSWORT <= len(_normal(neu)) <= MAX_PASSWORT:
        raise PasswortFehler(f"Das Passwort braucht {MIN_PASSWORT} bis {MAX_PASSWORT} Zeichen.")
    if any("\ud800" <= z <= "\udfff" for z in neu):  # z. B. falsch eingestelltes Terminal
        raise PasswortFehler("Das Passwort enthält ungültige Zeichen.")


def _startpasswort() -> str:
    return "-".join("".join(secrets.choice(ZEICHEN) for _ in range(5)) for _ in range(4))


# ---------------------------------------------------------------- Anmeldung

def _versuch_reservieren(wer) -> bool:
    """False = gesperrt. 5 Fehlversuche → 5 Minuten Sperre (Brute-Force-Schutz).

    Zählt schon vor der Passwortprüfung, sonst kämen parallele Versuche durch.
    Nur ein Erfolg setzt den Zähler zurück, ein Fehler bei der Prüfung nicht.
    """
    with _lock:
        anzahl, sperre_bis = _fehlversuche.get(wer, (0, 0))
        if sperre_bis > time.time():
            return False
        anzahl = 1 if sperre_bis else anzahl + 1  # nach abgelaufener Sperre neu zählen
        _fehlversuche[wer] = (anzahl, time.time() + SPERRE_S if anzahl >= MAX_FEHL else 0)
        return True


def _erfolg(*wer) -> None:
    with _lock:
        for w in wer:
            _fehlversuche.pop(w, None)


def login(user: str, password: str, client_ip: str = "?") -> dict | None:
    """None = abgelehnt. Gesperrte Versuche kommen nicht ins Protokoll: Sonst könnte
    jedes Gerät im Netz es ohne Anmeldung füllen und echte Einträge verdrängen.

    Zählt auch je Gerät und Konto: Sonst könnte man fremde Passwörter beliebig oft raten,
    wenn eine eigene Anmeldung zwischendurch den Zähler der IP zurücksetzt. Nicht je Konto
    allein, sonst könnte jedes Gerät den Admin aussperren.
    """
    # Als Hash, denn im Namensfeld landet manchmal das Passwort
    konto_hier = (client_ip, hashlib.sha256(user.encode("utf-8", "surrogatepass")).digest())
    if not (_versuch_reservieren(client_ip) and _versuch_reservieren(konto_hier)):
        return None
    # Ungültiges Unicode im Namen kann SQLite nicht lesen
    konto = db.konto(user) if user.isprintable() else None
    gespeichert = konto["hash"] if konto else None
    sess = _sitzung(user, gespeichert) if _passwort_ok(password, gespeichert) else None
    if sess:
        _erfolg(client_ip, konto_hier)
    else:
        # Ohne Benutzername: dort landet versehentlich oft das Passwort
        db.audit("?", "login-fehlgeschlagen", "", client_ip)
    return sess


def _sitzung(user: str, hash_: str) -> dict | None:
    """Neue Sitzung. None = der geprüfte Hash gilt inzwischen nicht mehr."""
    jetzt = time.time()
    for alt, s in list(SESSIONS.items()):  # sonst wächst die Liste, bis der Server neu startet
        if s["bis"] < jetzt:
            SESSIONS.pop(alt, None)
    token = secrets.token_hex(32)
    SESSIONS[token] = {"user": user, "hash": hash_, "bis": time.time() + SITZUNG_S}
    sess = session(token)
    return {"token": token, **sess} if sess else None


def session(token: str) -> dict | None:
    """Gültige Sitzung mit aktueller Rolle (Entzug und neues Passwort wirken sofort)."""
    s = SESSIONS.get(token)
    if not s:
        return None
    konto = db.konto(s["user"])
    if not konto or konto["hash"] != s["hash"] or s["bis"] < time.time():
        logout(token)
        return None
    return {"user": s["user"], "role": konto["role"], "startpasswort": bool(konto["start"])}


def logout(token: str) -> None:
    SESSIONS.pop(token, None)


def passwort_aendern(token: str, alt: str, neu: str, client_ip: str) -> dict | None:
    """Eigenes Passwort ändern; liefert eine neue Sitzung, alle bisherigen enden.

    Zählt auch je Nutzer: Sonst könnte eine fremde Sitzung beliebig oft raten, wenn
    zwischendurch eine eigene Anmeldung den Zähler der IP zurücksetzt.
    """
    s = SESSIONS.get(token)
    if not s:
        return None
    passwort_pruefen(neu)
    if _normal(neu) == _normal(alt):
        raise PasswortFehler("Das neue Passwort muss sich vom bisherigen unterscheiden.")
    user, wer = s["user"], (s["user"],)
    if not (_versuch_reservieren(wer) and _versuch_reservieren(client_ip)):
        raise PasswortFehler("Zu viele Versuche. Bitte 5 Minuten warten.")
    if not _passwort_ok(alt, s["hash"]):
        db.audit("?", "passwort-aendern-fehlgeschlagen", "", client_ip)
        raise PasswortFehler("Das bisherige Passwort stimmt nicht. Nach 5 Versuchen 5 Minuten Pause.")
    hash_ = passwort_hash(neu)
    if not db.passwort_aendern(user, s["hash"], hash_):
        return None  # inzwischen geändert, zurückgesetzt oder entfernt
    _erfolg(wer, client_ip)
    db.audit(user, "passwort-geaendert")
    return _sitzung(user, hash_)


# ---------------------------------------------------------------- Nutzerverwaltung

load_users = db.load_users  # kompatibilität für server.py
LetzterAdmin = db.LetzterAdmin
ROLLEN = ("admin", "nutzer")


def name_ok(user: str) -> bool:
    return re.fullmatch(r"[\w.@-]+", user) is not None


def register(user: str, role: str) -> str | None:
    """Konto anlegen (Admin-Funktion); liefert das Startpasswort, es wird nie gespeichert.
    None = ungültig oder schon vorhanden."""
    if not name_ok(user) or role not in ROLLEN:
        return None
    start = _startpasswort()
    return start if db.nutzer_neu(user, role, passwort_hash(start)) else None


def zuruecksetzen(user: str) -> str | None:
    """Neues Startpasswort (Admin-Funktion). None = den Nutzer gibt es nicht."""
    start = _startpasswort()
    return start if db.startpasswort_setzen(user, passwort_hash(start)) else None


def set_role(user: str, role: str) -> bool:
    return role in ROLLEN and db.nutzer_rolle(user, role)


remove = db.nutzer_entfernen
