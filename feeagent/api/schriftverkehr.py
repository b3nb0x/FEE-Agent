"""Vorlagen und beA."""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .. import db
from .gemeinsam import fall_ordner, require_admin

router = APIRouter()


class Vorlage(BaseModel):
    name: str
    text: str


@router.get("/api/vorlagen")
def vorlagen_liste():
    return db.vorlagen()


@router.post("/api/vorlagen")
def vorlage_speichern_api(request: Request, v: Vorlage):
    require_admin(request)
    if not v.name.strip() or not v.text.strip():
        raise HTTPException(400, "Name und Text erforderlich")
    db.vorlage_speichern(v.name.strip()[:100], v.text[:5000])
    return {"ok": True}


@router.delete("/api/vorlagen/{name}")
def vorlage_weg(name: str, request: Request):
    require_admin(request)
    db.vorlage_weg(name)
    return {"ok": True}


class BeaEntwurf(BaseModel):
    titel: str
    text: str
    empfaenger: str = ""


@router.post("/api/mandates/{slug}/bea/outbox")
def bea_outbox_neu(slug: str, b: BeaEntwurf, request: Request):
    """beA-Postausgang-Entwurf anlegen (zum beA-Client senden)."""
    require_admin(request)
    p = fall_ordner(slug)
    from .. import bea
    meta = db.meta(slug)
    return bea.entwurf_erstellen(p, b.titel, b.text, b.empfaenger,
                                 meta.get("aktenzeichen", ""))


@router.get("/api/mandates/{slug}/bea/outbox")
def bea_outbox_liste(slug: str):
    p = fall_ordner(slug)
    from .. import bea
    return bea.outbox_liste(p)


@router.post("/api/mandates/{slug}/bea/inbox")
def bea_inbox(slug: str, request: Request):
    """beA-Posteingang des beA-Clients importieren (~/bea-inbox/)."""
    require_admin(request)
    p = fall_ordner(slug)
    from .. import bea, fristen as fee_fristen
    r = bea.posteingang_importieren(p)
    if r.get("ok") and r.get("neu"):
        r["fristen_neu"] = fee_fristen.auto_eintragen(p, slug, db)
    return r
