"""Paperless-Verwaltung und Rechnungen an die Kanzlei (nur Admin)."""
import threading
from datetime import date
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .. import agent, db, kosit, ocr, paperless
from ..schutz import upload_lesen
from .gemeinsam import fall_ordner, nutzer, originale, require_admin

router = APIRouter()


@router.get("/api/paperless/status")
def status(request: Request):
    require_admin(request)
    return paperless.status()


@router.post("/api/paperless/test")
def verbindungstest(request: Request):
    require_admin(request)
    try:
        paperless.verbindung_pruefen()
    except paperless.PaperlessFehler as e:
        return {"ok": False, "fehler": str(e)}
    paperless.sofort()
    return {"ok": True}


class Aktiv(BaseModel):
    aktiv: bool


@router.put("/api/paperless/aktiv")
def aktiv_setzen(a: Aktiv, request: Request):
    """Ausschalten stoppt nur neue Übergaben. Offene Löschaufträge laufen weiter."""
    require_admin(request)
    kennung = ""
    if a.aktiv:
        try:
            kennung = paperless.zugang()["kennung"]
        except paperless.PaperlessFehler as e:
            raise HTTPException(409, str(e))

    def setzen(cfg):
        if a.aktiv and cfg["angehalten"]:
            return "Paperless ist angehalten. Bitte zuerst fortsetzen."
        if a.aktiv and cfg["zugang"] not in ("", kennung):
            return paperless.ANDERES
        cfg.update(aktiv=a.aktiv, **({"zugang": kennung} if a.aktiv else {}))
        return ""
    if grund := db.paperless_aendern(setzen):
        raise HTTPException(409, grund)
    db.audit(nutzer(request), "paperless-" + ("ein" if a.aktiv else "aus"))
    paperless.sofort()
    return {"ok": True}


@router.post("/api/paperless/fortsetzen")
def fortsetzen(request: Request):
    """Nach einer Wiederherstellung: Offene Löschaufträge laufen wieder, Senden bleibt aus."""
    require_admin(request)
    db.paperless_aendern(lambda cfg: cfg.update(angehalten=False))
    db.audit(nutzer(request), "paperless-fortgesetzt")
    paperless.sofort()
    return {"ok": True}


@router.post("/api/paperless/abgleich", status_code=202)
def abgleich(request: Request):
    """Startet nur. Das Ergebnis steht im Status."""
    require_admin(request)
    paperless.abgleich_starten()
    return {"ok": True}


def _uebergeben(mandate: str, ordner: Path, name: str, request: Request) -> dict:
    if name not in originale(ordner):
        raise HTTPException(404, "Dokument nicht gefunden")
    if not db.paperless()["aktiv"]:
        raise HTTPException(409, "Die Übergabe an Paperless ist ausgeschaltet. "
                                 "Ein Admin kann sie in der Verwaltung einschalten.")
    if not paperless.uebergeben(mandate, name, nutzer(request)):
        raise HTTPException(409, "Dieses Dokument ist schon vorgemerkt oder übergeben")
    return {"ok": True}


@router.post("/api/mandates/{slug}/paperless")
def dokument_uebergeben(slug: str, request: Request, name: str):
    """Vorhandenes Dokument vormerken oder nach einer Ablehnung neu übergeben."""
    require_admin(request)
    return _uebergeben(slug, fall_ordner(slug), name, request)


# ---------------------------------------------------------------- Rechnungen an die Kanzlei

_ablage = threading.Lock()  # gleichzeitige Dateien mit gleichem Namen nie überschreiben


@router.get("/api/kanzleirechnungen")
def rechnungen(request: Request):
    require_admin(request)
    kopien, pruefungen = db.uebergaben(""), db.kanzleirechnung_pruefungen()
    docs = originale(agent.kanzlei_ordner())
    fehlen = [{"name": n, "bytes": None, "datum": "", "paperless": paperless.anzeige(u),
               "kosit": pruefungen.get(n)} for n, u in kopien.items() if n not in docs]
    return fehlen + [{"name": f.name, "bytes": f.stat().st_size,
                      "datum": date.fromtimestamp(f.stat().st_mtime).isoformat(),
                      "paperless": paperless.anzeige(kopien.get(f.name)),
                      "kosit": pruefungen.get(f.name)}
                     for f in sorted(docs.values(), key=lambda f: f.stat().st_mtime,
                                     reverse=True)]


@router.post("/api/kanzleirechnungen")
def rechnung_hochladen(request: Request, file: UploadFile = File(...)):
    """Nur speichern: kein Fall, keine KI, keine Fristen. XML wird mit KoSIT geprüft."""
    require_admin(request)
    name = Path(file.filename or "").name
    if not name.isprintable() or not 0 < len(name.encode()) <= 200:
        raise HTTPException(400, "Der Dateiname fehlt, ist zu lang oder enthält Sonderzeichen")
    daten = upload_lesen(file)
    if not daten:
        raise HTTPException(400, "Die Datei ist leer")
    ordner = agent.kanzlei_ordner() / "eingang"
    with _ablage:
        ordner.mkdir(parents=True, exist_ok=True)
        name = ocr._ablegen(ordner, name, daten).name
    db.audit(nutzer(request), "kanzleirechnung-upload", "", name)
    paperless.vormerken(name, agent.kanzlei_ordner())
    ergebnis = None
    # Auch eine abgelehnte Rechnung bleibt gespeichert: Sie ist ein Beleg
    if Path(name).suffix.lower() == ".xml":
        ergebnis = kosit.pruefen(daten)
        db.kanzleirechnung_pruefung_setzen(name, ergebnis)
    return {"ok": True, "name": name, "kosit": ergebnis}


@router.get("/api/kanzleirechnungen/{name}")
def rechnung_laden(name: str, request: Request):
    require_admin(request)
    f = originale(agent.kanzlei_ordner()).get(name)
    if not f:
        raise HTTPException(404, "Datei nicht gefunden")
    db.audit(nutzer(request), "kanzleirechnung-abruf", "", name)
    return FileResponse(f, media_type="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}"})


@router.post("/api/kanzleirechnungen/{name}/paperless")
def rechnung_uebergeben(name: str, request: Request):
    require_admin(request)
    return _uebergeben("", agent.kanzlei_ordner(), name, request)
