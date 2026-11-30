"""Sicherungen von Hand und automatisch (nur Admin)."""
import time
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .. import agent, autosicherung, db, schluessel, sicherung
from .gemeinsam import nutzer, require_admin

router = APIRouter()


def _fehler(e: sicherung.SicherungsFehler) -> HTTPException:
    return HTTPException(409 if isinstance(e, sicherung.Belegt) else 400, str(e))


class Sicherung(BaseModel):
    passwort: str = Field("", max_length=200)


@router.post("/api/sicherung")
def sicherung_api(request: Request, s: Sicherung | None = None):
    require_admin(request)
    passwort = s.passwort if s else ""
    if passwort and (len(passwort) < 12 or not passwort.isprintable()):
        raise HTTPException(400, "Passwort: mindestens 12 druckbare Zeichen")
    try:
        r = sicherung.erstellen(agent.MANDATE_DIR, passwort)
    except sicherung.Belegt as e:
        raise _fehler(e)
    except Exception as e:  # noqa: BLE001 – meldung() verrät keine Fall- oder Dateinamen
        raise HTTPException(500, f"Sicherung fehlgeschlagen: {sicherung.meldung(e)}")
    db.audit(nutzer(request), "sicherung", "", r["datei"])
    return r


# ---------------------------------------------------------------- Automatisch

@router.get("/api/sicherung/status")
def status(request: Request):
    require_admin(request)
    return autosicherung.status()


class Schluessel(BaseModel):
    text: str = Field(max_length=schluessel.MAX_TEXT)


class SchluesselBestaetigt(Schluessel):
    fingerabdruck: str = Field(max_length=64)
    verglichen: Literal[True]  # Admin hat ihn mit dem Schlüsselgerät verglichen


def _pruefen(text: str) -> dict:
    try:
        return schluessel.pruefen(text)
    except sicherung.SicherungsFehler as e:
        raise _fehler(e)


@router.post("/api/sicherung/schluessel/pruefen")
def schluessel_pruefen(s: Schluessel, request: Request):
    """Nur anzeigen, nichts speichern."""
    require_admin(request)
    r = _pruefen(s.text)
    return {"fingerabdruck": r["fingerabdruck"], "ablauf": r["ablauf"]}


@router.put("/api/sicherung/schluessel")
def schluessel_speichern(s: SchluesselBestaetigt, request: Request):
    """Schaltet die Automatik aus, bis der neue Schlüssel geprüft ist."""
    require_admin(request)
    r = _pruefen(s.text)
    if r["fingerabdruck"] != s.fingerabdruck:
        raise HTTPException(409, "Der Schlüssel passt nicht zum angezeigten Fingerabdruck")
    db.autosicherung_aendern(lambda cfg: cfg.update(
        schluessel=s.text.strip(), fingerabdruck=r["fingerabdruck"], ablauf=r["ablauf"],
        bestaetigt_am=0, code=None, aktiv=False))
    db.audit(nutzer(request), "autosicherung-schluessel", "", r["fingerabdruck"])
    return {"ok": True}


@router.post("/api/sicherung/code")
def code_erzeugen(request: Request):
    """Verschlüsselter Kontrollcode. Der Code selbst wird nicht gespeichert."""
    require_admin(request)
    cfg = db.autosicherung()
    if not cfg["schluessel"]:
        raise HTTPException(400, "Es ist noch kein öffentlicher Schlüssel gespeichert")
    try:
        nachricht, code = schluessel.code_erzeugen(cfg["schluessel"], cfg["fingerabdruck"])
    except sicherung.SicherungsFehler as e:
        raise _fehler(e)

    def merken(neu):
        if neu["schluessel"] != cfg["schluessel"]:
            return False
        neu["code"] = code
        return True
    if not db.autosicherung_aendern(merken):
        raise HTTPException(409, "Der Schlüssel wurde inzwischen geändert")
    db.audit(nutzer(request), "autosicherung-code-erzeugt")
    return {"nachricht": nachricht, "bis": code["bis"]}


class Code(BaseModel):
    code: str = Field(max_length=100)


@router.post("/api/sicherung/code/pruefen")
def code_pruefen(c: Code, request: Request):
    require_admin(request)

    def pruefen(cfg):  # in einer Transaktion: parallele Versuche zählen alle
        if not schluessel.code_gueltig(cfg["code"]):
            return "abgelaufen"
        cfg["code"]["versuche"] += 1
        if not schluessel.code_stimmt(cfg["code"], c.code, cfg["fingerabdruck"]):
            return "falsch"
        cfg.update(code=None, bestaetigt_am=int(time.time()))
        return "ok"
    ergebnis = db.autosicherung_aendern(pruefen)
    if ergebnis == "abgelaufen":
        raise HTTPException(409, "Der Code ist abgelaufen oder wurde zu oft falsch "
                                 "eingegeben. Bitte einen neuen erzeugen.")
    db.audit(nutzer(request), "autosicherung-code-" + ergebnis)
    if ergebnis == "falsch":
        raise HTTPException(400, "Der Code stimmt nicht")
    return {"ok": True}


@router.post("/api/sicherung/ziel", status_code=202)
def ziel_einrichten(request: Request):
    """Startet nur. Das Ergebnis steht im Status."""
    require_admin(request)
    try:
        autosicherung.ziel_einrichten(nutzer(request))
    except sicherung.SicherungsFehler as e:
        raise _fehler(e)
    return {"ok": True}


class Aktiv(BaseModel):
    aktiv: bool


@router.put("/api/sicherung/aktiv")
def aktiv_setzen(a: Aktiv, request: Request):
    require_admin(request)

    def setzen(cfg):
        if a.aktiv and (grund := autosicherung.hindernis(cfg)):
            return grund
        if a.aktiv != cfg["aktiv"]:
            cfg.update(aktiv=a.aktiv, aktiv_seit=int(time.time()) if a.aktiv else 0)
        return ""
    if grund := db.autosicherung_aendern(setzen):
        raise HTTPException(409, grund)
    db.audit(nutzer(request), "autosicherung-" + ("ein" if a.aktiv else "aus"))
    return {"ok": True}


@router.post("/api/sicherung/jetzt", status_code=202)
def jetzt_sichern(request: Request):
    require_admin(request)
    try:
        autosicherung.jetzt_starten()
    except sicherung.SicherungsFehler as e:
        raise _fehler(e)
    return {"ok": True}
