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


class UserRole(BaseModel):
    username: str
    role: str


@router.post("/api/login")
def do_login(l: LoginRequest, request: Request):
    sess = auth.login(l.username, l.password,
                      request.client.host if request.client else "?")
    ip = request.client.host if request.client else "?"
    if not sess:
        # Ohne Benutzername: dort landet versehentlich oft das Passwort
        db.audit("?", "login-fehlgeschlagen", "", ip)
        raise HTTPException(401, "Anmeldung fehlgeschlagen. PC-Konto prüfen, ggf. muss "
                                 "ein Admin es freigeben. Nach 5 Versuchen 5 Minuten Pause.")
    db.audit(sess["user"], "login", "", ip)
    resp = JSONResponse(content={"user": sess["user"], "role": sess["role"]})
    resp.set_cookie("fee_session", sess["token"], httponly=True,
                    samesite="strict", max_age=auth.SITZUNG_S,
                    secure=request.url.scheme == "https")
    return resp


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
    if not auth.register(u.username, u.role):
        raise HTTPException(400, "Nutzer/Rolle ungültig")
    db.audit(nutzer(request), "nutzer-registrieren", "", f"{u.username}: {u.role}")
    return {"ok": True}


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
