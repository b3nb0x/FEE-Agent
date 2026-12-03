"""Fristen, Termine und Kalender-Export."""
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

from .. import agent, db, feiertage
from .. import fristen as fee_fristen
from .gemeinsam import ID, datum_ok, fall_ordner, nutzer

router = APIRouter()


class Frist(BaseModel):
    datum: str   # JJJJ-MM-TT
    text: str
    vorfrist_tage: int = 0


def mit_hinweis(liste: list) -> list:
    """§ 193 BGB als Hinweis; das gespeicherte Datum bleibt (fristen.py)."""
    land = db.kanzlei().get("bundesland", "")
    for f in liste:
        f["hinweis_193"] = None if f["text"].startswith("⏰ Vorfrist") else \
            fee_fristen.hinweis_193(f["datum"], land)
    return liste


@router.get("/api/fristen")
def alle_fristen_api():
    """Wiedervorlage: Fristen über alle Mandate, sortiert."""
    return mit_hinweis(db.alle_fristen())


@router.get("/api/fristen/ort")
def fristen_ort():
    """Bundesland für Feiertage (§ 193 BGB) und was FEE-Agent nicht rechnen kann."""
    land = db.kanzlei().get("bundesland", "")
    return {"bundesland": land, "name": feiertage.LAENDER.get(land, ""), "laender": feiertage.LAENDER,
            "hinweis": feiertage.HINWEISE.get(land, "") if land else
            "Kein Bundesland eingestellt: Für § 193 BGB zählen nur die bundesweiten Feiertage. "
            "Ein Admin kann das Bundesland in der Verwaltung unter Kanzlei einstellen."}


@router.get("/api/mandates/{slug}/fristen")
def fristen_liste(slug: str):
    fall_ordner(slug)
    return mit_hinweis(db.fristen(slug))


@router.post("/api/mandates/{slug}/fristen")
def frist_neu(slug: str, f: Frist, request: Request):
    fall_ordner(slug)
    if not datum_ok(f.datum) or not f.text.strip() or not 0 <= f.vorfrist_tage <= 365:
        raise HTTPException(400, "Gültiges Datum (JJJJ-MM-TT), Text und "
                                 "Vorfrist von 0 bis 365 Tagen erforderlich")
    r = db.add_frist_mit_vorfrist(slug, f.datum, f.text.strip()[:500],
                                  f.vorfrist_tage)
    db.audit(nutzer(request), "frist-anlegen", slug, f"{f.datum} #{r['id']}")
    return r


@router.post("/api/mandates/{slug}/fristen/{fid}/erledigt")
def frist_erledigt(slug: str, fid: ID, request: Request):
    fall_ordner(slug)
    if not db.frist_erledigt(fid, slug):
        raise HTTPException(404, "Frist nicht gefunden")
    db.audit(nutzer(request), "frist-erledigt", slug, f"#{fid}")
    return {"ok": True}


@router.post("/api/mandates/{slug}/fristen/{fid}/oeffnen")
def frist_oeffnen(slug: str, fid: ID, request: Request):
    fall_ordner(slug)
    if not db.frist_erledigt(fid, slug, erledigt=False):
        raise HTTPException(404, "Frist nicht gefunden")
    db.audit(nutzer(request), "frist-wieder-geoeffnet", slug, f"#{fid}")
    return {"ok": True}


@router.put("/api/mandates/{slug}/fristen/{fid}")
def frist_aendern(slug: str, fid: ID, f: Frist, request: Request):
    fall_ordner(slug)
    if not datum_ok(f.datum) or not f.text.strip():
        raise HTTPException(400, "Gültiges Datum (JJJJ-MM-TT) und Text erforderlich")
    alt = db.frist_aendern(fid, slug, f.datum, f.text.strip()[:500])
    if not alt:
        raise HTTPException(404, "Frist nicht gefunden")
    db.audit(nutzer(request), "frist-aendern", slug,
             f"#{fid}: {alt['datum']} → {f.datum}; vorher: {alt['text']}")
    return {"ok": True}


class Termin(BaseModel):
    mandate: str = ""
    datum: str
    uhrzeit: str = ""
    titel: str


@router.get("/api/termine")
def termine_api(bis: str = "2100-12-31", mandate: str = ""):
    return db.termine_bis(bis, mandate or None)


@router.post("/api/termine")
def termin_api(t: Termin):
    if not datum_ok(t.datum) or not t.titel.strip() or \
            not re.fullmatch(r"(([01]?\d|2[0-3]):[0-5]\d)?", t.uhrzeit):
        raise HTTPException(400, "Datum (JJJJ-MM-TT), gültige Uhrzeit (HH:MM oder leer) "
                                 "und Titel erforderlich")
    if t.uhrzeit:
        t.uhrzeit = t.uhrzeit.zfill(5)  # "9:30" → "09:30", sonst falsch sortiert
    if t.mandate and not agent.mandate_path(t.mandate).exists():
        raise HTTPException(404, "Fall nicht gefunden")
    return db.termin_add(t.mandate or None, t.datum, t.uhrzeit[:5], t.titel.strip()[:200])


@router.delete("/api/termine/{tid}")
def termin_del_api(tid: ID):
    db.termin_del(tid)
    return {"ok": True}


@router.get("/api/kalender.ics")
def kalender_api(request: Request):
    from .. import kalender
    db.audit(nutzer(request), "kalender-export")
    return Response(
        kalender.ics(mit_hinweis([f for f in db.alle_fristen() if not f["erledigt"]]),
                     db.termine_bis("9999-12-31")),
        media_type="text/calendar",
        headers={"Content-Disposition": 'attachment; filename="fee-agent.ics"'})
