"""KI-Analyse, Wissensgraph und Gedächtnis."""
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .. import analysen, db, headroom, netconfig
from .. import graph as fee_graph
from .. import memory as fee_memory
from .gemeinsam import fall_ordner, load_config, nutzer

router = APIRouter()


class Analyse(BaseModel):
    frage: str = Field(max_length=20_000)
    extern_ok: bool = False  # Nutzer hat Übertragung an Cloud-Modell bestätigt


@router.post("/api/mandates/{slug}/analysen", status_code=202)
def analyse_starten(slug: str, a: Analyse, request: Request):
    fall_ordner(slug)
    if not a.frage.strip():
        raise HTTPException(400, "Bitte eine Frage eingeben")
    cfg = load_config()
    extern = netconfig.endpoint_extern(cfg["endpoint"])
    if extern and not a.extern_ok:
        raise HTTPException(409, "Cloud-Modell: Übertragung der Mandatsdaten erst bestätigen")
    with analysen.fall_sperre:
        # Ordner unter der Sperre erneut prüfen: Er kann gerade archiviert worden sein
        aid = analysen.starten(fall_ordner(slug), a.frage.strip(), cfg, nutzer(request))
        if aid is None:
            raise HTTPException(409, "In diesem Fall läuft schon eine Analyse")
        db.audit(nutzer(request), "ki-analyse", slug,
                 ("extern: " if extern else "lokal: ") + (urlsplit(cfg["endpoint"]).hostname or ""))
    return {"id": aid}


@router.get("/api/mandates/{slug}/analysen")
def analysen_liste(slug: str):
    fall_ordner(slug)
    return db.analysen(slug)


@router.get("/api/mandates/{slug}/analysen/{aid}")
def analyse_lesen(slug: str, aid: int):
    fall_ordner(slug)
    if not (a := db.analyse(aid, slug)):
        raise HTTPException(404, "Analyse nicht gefunden")
    return a


@router.post("/api/mandates/{slug}/analysen/{aid}/abbrechen")
def analyse_abbrechen(slug: str, aid: int, request: Request):
    with analysen.fall_sperre:  # sonst könnte der Protokolleintrag nach dem Löschen kommen
        if not db.analyse_abbrechen(aid, slug):
            raise HTTPException(409, "Diese Analyse läuft nicht mehr")
        db.audit(nutzer(request), "ki-analyse-abgebrochen", slug, f"#{aid}")
    return {"ok": True}


@router.get("/api/mandates/{slug}/graph")
def mandate_graph(slug: str):
    p = fall_ordner(slug)
    return fee_graph.save(p)


@router.get("/api/mandates/{slug}/memory")
def mandate_memory(slug: str, q: str = ""):
    p = fall_ordner(slug)
    if q:
        return fee_memory.search(p, q)
    return fee_memory.all_entries(p)


@router.get("/api/headroom")
def headroom_status():
    return headroom.status()
