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
_fehlversuche: dict = {}  # ip -> [anzahl, sperrzeit]
MAX_FEHL = 5
SPERRE_S = 300


def _rate_limit(ip: str) -> bool:
    """False = gesperrt. 5 Fehlversuche → 5 Minuten Sperre (Brute-Force-Schutz)."""
    eintrag = _fehlversuche.get(ip)
    if eintrag and eintrag[1] > time.time():
        return False
    return True


def _fehl_login(ip: str) -> None:
    anzahl, _ = _fehlversuche.get(ip, (0, 0))
    anzahl += 1
    sperre_bis = time.time() + SPERRE_S if anzahl >= MAX_FEHL else 0
    _fehlversuche[ip] = (anzahl, sperre_bis)


def _erfolgreich(ip: str) -> None:
    _fehlversuche.pop(ip, None)


def pam_check(user: str, password: str) -> bool:
    """PC-Konto gegen Linux-PAM prüfen. Benötigt Leserechte auf /etc/shadow:
    als Root starten oder GUI-Nutzer in die Gruppe 'shadow' aufnehmen."""
    try:
        import pam
        return bool(user) and pam.pam().authenticate(user, password)
    except Exception:
        return False


def login(user: str, password: str, client_ip: str = "?") -> dict | None:
    users = db.load_users()
    if not _rate_limit(client_ip):
        return None
    if not pam_check(user, password):
        _fehl_login(client_ip)
        return None
    _erfolgreich(client_ip)
    if not users:  # erster Account wird Admin (Bootstrap)
        users[user] = {"role": "admin"}
        db.save_users(users)
    elif user not in users:  # nur vom Admin registrierte Konten
        return None
    role = users[user]["role"]
    with _lock:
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
    users = db.load_users()
    if not re.fullmatch(r"[\w.@-]+", user) or role not in ("admin", "nutzer"):
        return False
    users.setdefault(user, {"role": role})
    db.save_users(users)
    return True


def letzter_admin(user: str) -> bool:
    return [n for n, u in db.load_users().items() if u["role"] == "admin"] == [user]


def set_role(user: str, role: str) -> bool:
    users = db.load_users()
    if user not in users or role not in ("admin", "nutzer"):
        return False
    users[user]["role"] = role
    db.save_users(users)
    return True


def remove(user: str) -> bool:
    users = db.load_users()
    if user not in users:
        return False
    del users[user]
    db.save_users(users)
    return True
