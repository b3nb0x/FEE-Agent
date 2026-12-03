"""Dokumente und Diktat."""
import shutil
from collections import Counter
import tempfile
from datetime import date
from typing import Annotated
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from .. import analysen, db, headroom, ocr, paperless
from .. import fristen as fee_fristen
from .. import graph as fee_graph
from .. import memory as fee_memory
from ..schutz import upload_lesen
from .gemeinsam import ID, fall_ordner, nutzer, originale, volltext_datei

router = APIRouter()


WEG = "Der Fall wurde inzwischen archiviert oder gelöscht"


def _ordner_liste(slug: str) -> list:
    """Unter fall_sperre: Für einen archivierten oder gelöschten Fall entstehen keine Ordnerzeilen."""
    with analysen.fall_sperre:
        fall_ordner(slug)
        return db.ordner_liste(slug)


def _upload_ziel(alle: list, ordner: str) -> dict:
    """Ordner für neue Dateien: der gewählte, sonst (ungültig, Papierkorb) der Eingang."""
    return next((o for o in alle if str(o["id"]) == ordner.strip() and o["fest"] != "papierkorb"),
                alle[0])


@router.post("/api/mandates/{slug}/documents")
def upload_document(slug: str, request: Request, file: UploadFile = File(...),
                    ordner: str = Form("")):
    p = fall_ordner(slug)
    # filename sanitizen: "../../x" darf nicht aus der Temp-Datei ausbrechen
    safe_name = Path(file.filename or "").name or "upload"
    daten = upload_lesen(file)
    ziel = _upload_ziel(_ordner_liste(slug), ordner)
    db.audit(nutzer(request), "dokument-upload", slug, f"{safe_name} → {ziel['name']}")
    vorher = set(originale(p))  # schon einsortierte identische Dateien nicht verschieben
    result = {}
    try:
        with tempfile.TemporaryDirectory(prefix="fee_") as td:
            tmp = Path(td) / safe_name
            tmp.write_bytes(daten)
            try:
                result = headroom.run_heavy(ocr.process_document, tmp, p)
                if result.get("ok"):
                    fee_graph.save(p)  # Wissensgraph nach neuem Dokument aktualisieren
            except RuntimeError as e:
                result = {"ok": False, "fehler": str(e), "dateien": result.get("dateien")}
        # Der Fall kann während der Texterkennung archiviert oder gelöscht worden sein: dann
        # nichts mehr in die Datenbank schreiben
        if not p.exists():
            raise FileNotFoundError(p)
        if result.get("ok"):
            # Fristen automatisch aus allen Dokumenten erkennen und eintragen. Ohne Sperre: liest alle
            # Texte des Falls und würde sonst jede Dateiliste so lange aufhalten.
            fee_fristen.auto_eintragen(p, slug, db)
        with analysen.fall_sperre:
            if not p.exists():
                raise FileNotFoundError(p)
            # Auch E-Mail-Anhänge und gespeicherte, aber unlesbare Originale landen im gewählten
            # Ordner. Der kann inzwischen gelöscht sein: dann in den Eingang.
            if neu := [d for d in result.get("dateien") or [] if d not in vorher]:
                db.verschieben(slug, neu, _upload_ziel(db.ordner_liste(slug), str(ziel["id"]))["id"])
    except FileNotFoundError:
        raise HTTPException(409, WEG) from None
    if not result.get("ok"):
        return JSONResponse(status_code=422, content=result)
    return result


@router.post("/api/mandates/{slug}/diktat")
def diktat_api(slug: str, file: UploadFile = File(...)):
    """Audio-Diktat transkribieren (whisper CLI, falls installiert)."""
    p = fall_ordner(slug)
    import subprocess
    if not shutil.which("whisper"):
        return JSONResponse(status_code=422, content={
            "ok": False, "fehler": "whisper nicht installiert – "
            "pip install openai-whisper oder faster-whisper ins .venv"})
    # Audio und Abschrift sind vertraulich: Ordner wird immer komplett gelöscht
    with tempfile.TemporaryDirectory(prefix="fee_") as td:
        tmp = Path(td) / ("diktat" + (Path(file.filename or "").suffix or ".wav"))
        tmp.write_bytes(upload_lesen(file))
        try:
            r = subprocess.run(["whisper", str(tmp), "--model", "base",
                                "--language", "de", "--output_format", "txt",
                                "--output_dir", td],
                               capture_output=True, text=True, timeout=600)
        except subprocess.TimeoutExpired:
            return JSONResponse(status_code=422, content={
                "ok": False, "fehler": "Transkription dauerte zu lange (max. 10 Minuten)"})
        out = tmp.with_suffix(".txt")
        text = out.read_text(encoding="utf-8").strip() if out.exists() else ""
    if r.returncode != 0 or not text:
        return JSONResponse(status_code=422, content={
            "ok": False, "fehler": "Transkription fehlgeschlagen: " + r.stderr[-300:]})
    fee_memory.add(p, "notiz", "🎙️ Diktat: " + text, quelle="diktat")
    return {"ok": True, "text": text}


@router.get("/api/mandates/{slug}/dokumente")
def dokumente_liste(slug: str):
    p = fall_ordner(slug)
    docs = sorted(originale(p).values(), key=lambda f: f.stat().st_mtime, reverse=True)
    kopien = db.uebergaben(slug)
    ordner_von = _ordner_von(slug, docs)
    return [{"name": f.name, "bytes": f.stat().st_size, "ordner": ordner_von[f.name],
             "datum": date.fromtimestamp(f.stat().st_mtime).isoformat(),
             "text": volltext_datei(p, f) is not None,
             "paperless": paperless.anzeige(kopien.get(f.name))} for f in docs]


@router.get("/api/mandates/{slug}/dokumente/{name}")
def dokument_laden(slug: str, name: str, request: Request):
    f = originale(fall_ordner(slug)).get(name)
    if not f:
        raise HTTPException(404, "Dokument nicht gefunden")
    db.audit(nutzer(request), "dokument-abruf", slug, name)
    # Immer Download, nie im Browser anzeigen: HTML/SVG könnte Skripte enthalten
    return FileResponse(f, media_type="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}"})


@router.get("/api/mandates/{slug}/dokumente/{name}/text")
def dokument_text(slug: str, name: str, request: Request):
    p = fall_ordner(slug)
    f = originale(p).get(name)
    t = volltext_datei(p, f) if f else None
    if not t:
        raise HTTPException(404, "Kein Text vorhanden")
    db.audit(nutzer(request), "dokument-abruf", slug, f"{name} (Text)")
    return {"text": t.read_text(encoding="utf-8", errors="replace")}


# ------------------------------------------------------------------ Ordner

def _ordner_von(slug: str, docs) -> dict:
    """Name → Ordner-ID. Ohne (gültige) Zuordnung: Eingang."""
    alle = _ordner_liste(slug)
    ids = {o["id"] for o in alle}
    zu = db.zuordnung(slug)
    return {f.name: zu[f.name] if zu.get(f.name) in ids else alle[0]["id"] for f in docs}


@router.get("/api/mandates/{slug}/ordner")
def ordner_baum(slug: str):
    p = fall_ordner(slug)
    zaehler = Counter(_ordner_von(slug, originale(p).values()).values())
    return [{**o, "anzahl": zaehler[o["id"]]} for o in _ordner_liste(slug)]


class OrdnerNeu(BaseModel):
    name: str = Field(max_length=200)
    eltern: Annotated[int, Field(ge=1, le=2**63 - 1)] | None = None


class OrdnerName(BaseModel):
    name: str = Field(max_length=200)


class Verschieben(BaseModel):
    namen: list[str] = Field(min_length=1, max_length=1000)
    ordner: Annotated[int, Field(ge=1, le=2**63 - 1)]


def _ordner_aendern(slug: str, aktion):
    """Unter fall_sperre: Archivieren und Ordneränderungen laufen nicht gleichzeitig."""
    with analysen.fall_sperre:
        p = fall_ordner(slug)
        try:
            return aktion(p)
        except LookupError as e:
            raise HTTPException(404, str(e))
        except ValueError as e:
            raise HTTPException(400, str(e))
        except db.OrdnerBelegt:
            raise HTTPException(409, "Der Ordner ist nicht leer. Bitte zuerst alle Dateien in einen "
                                     "anderen Ordner verschieben und Unterordner löschen.")


@router.post("/api/mandates/{slug}/ordner")
def ordner_anlegen(slug: str, o: OrdnerNeu, request: Request):
    oid = _ordner_aendern(slug, lambda p: db.ordner_neu(slug, o.name, o.eltern))
    db.audit(nutzer(request), "ordner-neu", slug, o.name.strip())
    return {"ok": True, "id": oid}


@router.patch("/api/mandates/{slug}/ordner/{oid}")
def ordner_umbenennen(slug: str, oid: ID, o: OrdnerName, request: Request):
    alt = _ordner_aendern(slug, lambda p: db.ordner_umbenennen(slug, oid, o.name))
    db.audit(nutzer(request), "ordner-umbenennen", slug, f"{alt} → {o.name.strip()}")
    return {"ok": True}


@router.delete("/api/mandates/{slug}/ordner/{oid}")
def ordner_loeschen(slug: str, oid: ID, request: Request):
    name = _ordner_aendern(slug, lambda p: db.ordner_loeschen(slug, oid, set(originale(p))))
    db.audit(nutzer(request), "ordner-loeschen", slug, name)
    return {"ok": True}


@router.post("/api/mandates/{slug}/dokumente/verschieben")
def dokumente_verschieben(slug: str, v: Verschieben, request: Request):
    def aktion(p):
        fehlt = set(v.namen) - set(originale(p))
        if fehlt:
            raise LookupError("Dokument nicht gefunden")
        return db.verschieben(slug, sorted(set(v.namen)), v.ordner)
    ziel = _ordner_aendern(slug, aktion)
    db.audit(nutzer(request), "dokument-verschieben", slug,
             f"{', '.join(sorted(set(v.namen)))} → {ziel}")
    return {"ok": True}
