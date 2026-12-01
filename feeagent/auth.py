"""FEE-Agent auth – Anmeldung per PC-Konto (PAM), Sitzungen, Rollen.

Nutzer/Rollen liegen in der SQLite-DB (feeagent/db.py). Der erste
angemeldete Account wird automatisch Admin und darf in der GUI weitere
PC-Konten registrieren und Rollen vergeben (admin | nutzer).
"""
import re
import secrets
import threading
import time

from . import db

SESSIONS: dict = {}  # token -> {"user", "bis"}
SITZUNG_S = 12 * 3600
_lock = threading.Lock()
_fehlversuche: dict = {}  # ip -> (Versuche ohne Erfolg, gesperrt bis)
MAX_FEHL = 5
SPERRE_S = 300


def _versuch_reservieren(ip: str) -> bool:
    """False = gesperrt. 5 Fehlversuche → 5 Minuten Sperre (Brute-Force-Schutz).

    Zählt schon vor der PAM-Prüfung, sonst kämen parallele Versuche durch.
    Nur ein Erfolg setzt den Zähler zurück, ein PAM-Fehler nicht.
    """
    with _lock:
        anzahl, sperre_bis = _fehlversuche.get(ip, (0, 0))
        if sperre_bis > time.time():
            return False
        anzahl = 1 if sperre_bis else anzahl + 1  # nach abgelaufener Sperre neu zählen
        _fehlversuche[ip] = (anzahl, time.time() + SPERRE_S if anzahl >= MAX_FEHL else 0)
        return True


def pam_check(user: str, password: str) -> bool:
    """PC-Konto gegen Linux-PAM prüfen. Benötigt Leserechte auf /etc/shadow:
    als Root starten oder GUI-Nutzer in die Gruppe 'shadow' aufnehmen."""
    try:
        import pam
        return bool(user) and pam.pam().authenticate(user, password)
    except Exception:
        return False


def login(user: str, password: str, client_ip: str = "?") -> dict | None:
    """None = abgelehnt. Gesperrte Versuche kommen nicht ins Protokoll: Sonst könnte
    jedes Gerät im Netz es ohne Anmeldung füllen und echte Einträge verdrängen."""
    if not _versuch_reservieren(client_ip):
        return None
    sess = _anmelden(user, password, client_ip)
    if not sess:
        # Ohne Benutzername: dort landet versehentlich oft das Passwort
        db.audit("?", "login-fehlgeschlagen", "", client_ip)
    return sess


def _anmelden(user: str, password: str, client_ip: str) -> dict | None:
    if not pam_check(user, password):
        return None
    with _lock:  # erst hier laden: remove() kann während der PAM-Prüfung gelaufen sein
        _fehlversuche.pop(client_ip, None)
        users = db.load_users()
        if not users:  # erster Account wird Admin (Bootstrap)
            users[user] = {"role": "admin"}
            db.save_users(users)
        elif user not in users:  # nur vom Admin registrierte Konten
            return None
        role = users[user]["role"]
        token = secrets.token_hex(32)
        SESSIONS[token] = {"user": user, "bis": time.time() + SITZUNG_S}
    return {"token": token, "user": user, "role": role}


def session(token: str) -> dict | None:
    """Gültige Sitzung mit aktueller Rolle (Entzug wirkt sofort)."""
    s = SESSIONS.get(token)
    if not s:
        return None
    nutzer = db.load_users().get(s["user"])
    if not nutzer or s["bis"] < time.time():
        logout(token)
        return None
    return {"user": s["user"], "role": nutzer["role"]}


def logout(token: str) -> None:
    SESSIONS.pop(token, None)


load_users = db.load_users  # kompatibilität für server.py


def register(user: str, role: str) -> bool:
    """PC-Konto vorab registrieren (Admin-Funktion)."""
    if not re.fullmatch(r"[\w.@-]+", user) or role not in ("admin", "nutzer"):
        return False
    with _lock:  # sonst käme ein gleichzeitig entfernter Nutzer zurück
        users = db.load_users()
        users.setdefault(user, {"role": role})
        db.save_users(users)
    return True


class LetzterAdmin(Exception):
    """Ohne diesen Nutzer gäbe es keinen Admin mehr."""


def letzter_admin(user: str) -> bool:
    return [n for n, u in db.load_users().items() if u["role"] == "admin"] == [user]


def set_role(user: str, role: str) -> bool:
    with _lock:
        if role != "admin" and letzter_admin(user):
            raise LetzterAdmin
        users = db.load_users()
        if user not in users or role not in ("admin", "nutzer"):
            return False
        users[user]["role"] = role
        db.save_users(users)
    return True


def remove(user: str) -> bool:
    with _lock:
        if letzter_admin(user):
            raise LetzterAdmin
        users = db.load_users()
        if user not in users:
            return False
        del users[user]
        db.save_users(users)
        # Sonst gälte ein altes Cookie wieder, wenn der Name neu freigegeben wird
        for token, s in list(SESSIONS.items()):
            if s["user"] == user:
                logout(token)
    return True
