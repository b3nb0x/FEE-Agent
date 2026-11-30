"""Datenschutzhinweis für das Anfrageformular: öffentlich lesen, als Admin pflegen."""
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .. import datenschutz, db
from .gemeinsam import nutzer, require_admin

router = APIRouter()


@router.get("/api/anfrage/info")
def anfrage_info():
    """Öffentlich: Ist das Formular an, und welcher Hinweis gilt?"""
    f = db.datenschutz_aktiv()
    return {"aktiv": bool(f), "id": f["id"] if f else None, "text": f["text"] if f else ""}


@router.get("/api/datenschutz")
def lesen(request: Request):
    require_admin(request)
    aktiv = db.datenschutz_aktiv()
    return {"vorlage": datenschutz.vorlage(), "fassungen": db.datenschutz_fassungen(),
            "aktiv": aktiv["id"] if aktiv else None,
            "geaendert": datenschutz.stammdaten_geaendert() if aktiv else []}


class Entwurf(BaseModel):
    text: str = Field(max_length=datenschutz.MAX_TEXT)


@router.post("/api/datenschutz")
def entwurf_speichern(e: Entwurf, request: Request):
    """Jeder Entwurf ist eine neue Fassung, vorhandene ändern sich nie."""
    require_admin(request)
    fid = db.datenschutz_neu(e.text, nutzer(request))
    db.audit(nutzer(request), "datenschutz-entwurf", "", f"#{fid}")
    return {"id": fid}


class Freigabe(BaseModel):
    id: int = Field(ge=1, lt=2**63)
    geprueft: Literal[True]  # Admin bestätigt die rechtliche Prüfung


@router.post("/api/datenschutz/freigeben")
def freigeben(f: Freigabe, request: Request):
    require_admin(request)
    with datenschutz.sperre:
        if not (fassung := db.datenschutz_fassung(f.id)):
            raise HTTPException(404, "Fassung nicht gefunden")
        if grund := datenschutz.hindernis(fassung["text"]):
            raise HTTPException(400, grund)
        if not db.datenschutz_freigeben(f.id, nutzer(request)):
            raise HTTPException(409, "Diese Fassung wurde schon einmal freigegeben. "
                                     "Bitte den Text als neuen Entwurf speichern.")
        db.audit(nutzer(request), "datenschutz-freigegeben", "", f"#{f.id}")
    return {"ok": True}


@router.post("/api/datenschutz/deaktivieren")
def deaktivieren(request: Request):
    require_admin(request)
    with datenschutz.sperre:
        if not (aktiv := db.datenschutz_aktiv()):
            raise HTTPException(409, "Das Anfrageformular ist schon ausgeschaltet")
        db.datenschutz_deaktivieren()
        db.audit(nutzer(request), "datenschutz-deaktiviert", "", f"#{aktiv['id']}")
    return {"ok": True}
