"""Anmeldung, Sitzung und Nutzerverwaltung."""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .. import auth, db
from .gemeinsam import nutzer, require_admin

router = APIRouter()


class LoginRequest(BaseModel):
    username: str
    password: str


class PasswortNeu(BaseModel):
    bisher: str
    neu: str


class UserRole(BaseModel):
    username: str
    role: str


def _ip(request: Request) -> str:
    return request.client.host if request.client else "?"


def _mit_sitzung(request: Request, sess: dict) -> JSONResponse:
    token = sess.pop("token")  # steht nur im Cookie
    resp = JSONResponse(content=sess)
    resp.set_cookie("fee_session", token, httponly=True,
                    samesite="strict", max_age=auth.SITZUNG_S,
                    secure=request.url.scheme == "https")
    return resp


@router.post("/api/login")
def do_login(l: LoginRequest, request: Request):
    ip = _ip(request)
    sess = auth.login(l.username, l.password, ip)
    if not sess:
        raise HTTPException(401, "Anmeldung fehlgeschlagen. Benutzername und Passwort prüfen. "
                                 "Nach 5 Versuchen 5 Minuten Pause.")
    db.audit(sess["user"], "login", "", ip)
    return _mit_sitzung(request, sess)


@router.post("/api/passwort")
def passwort(p: PasswortNeu, request: Request):
    """Eigenes Passwort ändern, auch mit Startpasswort erlaubt (schutz.MIT_STARTPASSWORT)."""
    try:
        sess = auth.passwort_aendern(request.cookies.get("fee_session", ""),
                                     p.bisher, p.neu, _ip(request))
    except auth.PasswortFehler as e:
        raise HTTPException(400, str(e))
    if not sess:
        raise HTTPException(401, "Die Sitzung gilt nicht mehr. Bitte neu anmelden.")
    return _mit_sitzung(request, sess)


@router.post("/api/logout")
def do_logout(request: Request):
    auth.logout(request.cookies.get("fee_session", ""))
    resp = JSONResponse(content={"ok": True})
    resp.delete_cookie("fee_session")
    return resp


@router.get("/api/me")
def me(request: Request):
    return getattr(request.state, "user",
                   {"user": "", "role": ""})


@router.get("/api/users")
def users_list(request: Request):
    require_admin(request)
    return auth.load_users()


@router.post("/api/users")
def users_register(request: Request, u: UserRole):
    require_admin(request)
    start = auth.register(u.username, u.role)
    if not start:
        raise HTTPException(400, "Name oder Rolle ist ungültig, oder das Konto gibt es schon. "
                                 "Erlaubt sind Buchstaben, Ziffern und . _ @ -")
    db.audit(nutzer(request), "nutzer-registrieren", "", f"{u.username}: {u.role}")
    return {"ok": True, "startpasswort": start}


@router.post("/api/users/passwort")
def users_passwort(request: Request, u: UserRole):
    """Neues Startpasswort. Es wird nur in dieser Antwort genannt."""
    require_admin(request)
    if u.username == nutzer(request):  # das ginge sonst ohne das bisherige Passwort
        raise HTTPException(400, "Dein eigenes Passwort änderst du unter „Passwort ändern“")
    start = auth.zuruecksetzen(u.username)
    if not start:
        raise HTTPException(404, "Nutzer nicht gefunden")
    db.audit(nutzer(request), "passwort-zuruecksetzen", "", u.username)
    return {"ok": True, "startpasswort": start}


@router.post("/api/users/role")
def users_role(request: Request, u: UserRole):
    require_admin(request)
    try:
        gefunden = auth.set_role(u.username, u.role)
    except auth.LetzterAdmin:
        raise HTTPException(400, "Der letzte Admin kann nicht herabgestuft werden")
    if not gefunden:
        raise HTTPException(404, "Nutzer nicht gefunden")
    db.audit(nutzer(request), "nutzer-rolle", "", f"{u.username}: {u.role}")
    return {"ok": True}


@router.post("/api/users/remove")
def users_remove(request: Request, u: UserRole):
    require_admin(request)
    try:
        gefunden = auth.remove(u.username)
    except auth.LetzterAdmin:
        raise HTTPException(400, "Der letzte Admin kann nicht entfernt werden")
    if not gefunden:
        raise HTTPException(404, "Nutzer nicht gefunden")
    db.audit(nutzer(request), "nutzer-entfernen", "", u.username)
    return {"ok": True}
