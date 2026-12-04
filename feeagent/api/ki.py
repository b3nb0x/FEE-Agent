"""KI-Analyse, Cloud-Freigabe, Wissensgraph und Gedächtnis."""
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints

from .. import analysen, db, freigabe, headroom
from .. import graph as fee_graph
from .. import memory as fee_memory
from .gemeinsam import ID, fall_ordner, nutzer, originale, require_admin, volltext_datei

router = APIRouter()


class Analyse(BaseModel):
    frage: str = Field(max_length=20_000)
    ziel: Literal["lokal", "cloud"] = "lokal"
    extern_ok: bool = False  # Nutzer hat die Übertragung für diese Analyse bestätigt,
    freigabe_id: int | None = None  # und zwar an das Ziel dieser Freigabe


@router.post("/api/mandates/{slug}/analysen", status_code=202)
def analyse_starten(slug: str, a: Analyse, request: Request):
    fall_ordner(slug)
    if not a.frage.strip():
        raise HTTPException(400, "Bitte eine Frage eingeben")
    if a.ziel == "cloud" and not a.extern_ok:
        raise HTTPException(409, "Cloud-Modell: Übertragung der Mandatsdaten erst bestätigen")
    with analysen.fall_sperre:
        # Ordner unter der Sperre erneut prüfen: Er kann gerade archiviert worden sein
        ordner = fall_ordner(slug)
        try:
            neu = analysen.starten(ordner, a.frage.strip(), a.ziel, nutzer(request),
                                    a.freigabe_id)
        except freigabe.Gesperrt as e:
            raise HTTPException(409, str(e))
        if neu is None:
            raise HTTPException(409, "In diesem Fall läuft schon eine Analyse")
        aid, ziel = neu
        db.audit(nutzer(request), "ki-analyse", slug, f"{a.ziel}: {freigabe.host(ziel)}")
    return {"id": aid}


class Ziel(BaseModel):
    ziel: Literal["lokal", "cloud"] = "lokal"
    extern_ok: bool = False
    freigabe_id: int | None = None


@router.post("/api/mandates/{slug}/dokumente/{name}/ki-fristen", status_code=202)
def ki_fristen(slug: str, name: str, z: Ziel, request: Request):
    """Fristen mit KI suchen. Ergebnis: ungeprüfte Vorschläge unter Fristen (auftrag fristen)."""
    if z.ziel == "cloud" and not z.extern_ok:
        raise HTTPException(409, "Cloud-Modell: Übertragung der Mandatsdaten erst bestätigen")
    with analysen.fall_sperre:
        ordner = fall_ordner(slug)
        f = originale(ordner).get(name)
        if not f:
            raise HTTPException(404, "Dokument nicht gefunden")
        if f.suffix.lower() == ".xml":  # E-Rechnungen: Fristen nur nach dem Wort „Frist“ (D4)
            raise HTTPException(400, "XML-Dateien sind von der KI-Fristsuche ausgenommen")
        if not (text := volltext_datei(ordner, f)):
            raise HTTPException(400, "Zu diesem Dokument gibt es keinen Text")
        try:
            neu = analysen.fristen_starten(ordner, name, text, z.ziel, nutzer(request),
                                           z.freigabe_id)
        except freigabe.Gesperrt as e:
            raise HTTPException(409, str(e))
        if neu is None:
            raise HTTPException(409, "In diesem Fall läuft schon eine KI-Analyse")
        aid, ziel = neu
        db.audit(nutzer(request), "ki-fristen", slug, f"{name} → {z.ziel}: {freigabe.host(ziel)}")
    return {"id": aid}


@router.get("/api/mandates/{slug}/ki-freigabe")
def freigabe_lesen(slug: str, request: Request):
    """Welche KI-Ziele in diesem Fall nutzbar sind. Nachweis und Verlauf nur für Admins."""
    fall_ordner(slug)
    ziele, alle = db.ki_ziele(), db.ki_freigaben(slug)
    cloud = ziele["cloud"]
    aktiv = next((f for f in alle if not f["widerrufen_am"] and not freigabe.fehler(cloud)
                  and (f["endpoint"], f["modell"]) == (cloud["endpoint"], cloud["model"])), None)
    out = {"aktiv": bool(aktiv), "id": aktiv["id"] if aktiv else None, "host": aktiv["host"] if aktiv else "",
           "modell": aktiv["modell"] if aktiv else "", "text": aktiv["text"] if aktiv else "",
           "ziele": {art: {"host": freigabe.host(z), "modell": z["model"],
                           "grund": freigabe.fehler(z)} for art, z in ziele.items()}}
    if request.state.user["role"] == "admin":
        out |= {"endpoint": cloud["endpoint"],
                "entwurf": freigabe.text(cloud), "verlauf": alle}
    return out


class Freigabe(BaseModel):
    endpoint: str = Field(max_length=500)  # wie angezeigt
    modell: str = Field(max_length=200)
    bestaetigt: Literal[True]
    nachweis: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10,
                                               max_length=500)]


@router.post("/api/mandates/{slug}/ki-freigabe")
def freigabe_erteilen(slug: str, f: Freigabe, request: Request):
    require_admin(request)
    with analysen.fall_sperre:
        fall_ordner(slug)
        try:
            return {"id": db.ki_freigeben(slug, f.endpoint, f.modell, f.nachweis, nutzer(request))}
        except freigabe.Gesperrt as e:
            raise HTTPException(409, str(e))


@router.delete("/api/mandates/{slug}/ki-freigabe")
def freigabe_widerrufen(slug: str, request: Request):
    require_admin(request)
    with analysen.fall_sperre:
        fall_ordner(slug)
        if not db.ki_widerrufen(slug, nutzer(request), "Von einem Admin widerrufen"):
            raise HTTPException(409, "Für diesen Fall gibt es keine aktive Freigabe")
    return {"ok": True}


@router.get("/api/mandates/{slug}/analysen")
def analysen_liste(slug: str):
    fall_ordner(slug)
    return db.analysen(slug)


@router.get("/api/mandates/{slug}/analysen/{aid}")
def analyse_lesen(slug: str, aid: ID):
    fall_ordner(slug)
    if not (a := db.analyse(aid, slug)):
        raise HTTPException(404, "Analyse nicht gefunden")
    return a


@router.post("/api/mandates/{slug}/analysen/{aid}/abbrechen")
def analyse_abbrechen(slug: str, aid: ID, request: Request):
    with analysen.fall_sperre:  # sonst könnte der Protokolleintrag nach dem Löschen kommen
        if not db.analyse_abbrechen(aid, slug):
            raise HTTPException(409, "Diese Analyse läuft nicht mehr")
        db.audit(nutzer(request), "ki-analyse-abgebrochen", slug, f"#{aid}")
    return {"ok": True}


@router.get("/api/mandates/{slug}/graph")
def mandate_graph(slug: str, request: Request):
    p = fall_ordner(slug)
    db.audit(nutzer(request), "zusammenhaenge-abruf", slug, "")  # enthält Textauszüge wie ein Dokumentabruf
    return fee_graph.save(p, [k["name"] for k in db.kontakte(slug)])


@router.get("/api/mandates/{slug}/memory")
def mandate_memory(slug: str, q: str = ""):
    p = fall_ordner(slug)
    if q:
        return fee_memory.search(p, q)
    return fee_memory.all_entries(p)


@router.get("/api/headroom")
def headroom_status():
    return headroom.status()
