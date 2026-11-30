"""Dokumente, Diktat und Paperless."""
import shutil
import tempfile
from datetime import date
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from .. import db, headroom, ocr
from .. import graph as fee_graph
from .. import memory as fee_memory
from ..schutz import upload_lesen
from .gemeinsam import fall_ordner, nutzer, originale, require_admin, volltext_datei

router = APIRouter()


@router.post("/api/mandates/{slug}/documents")
def upload_document(slug: str, request: Request, file: UploadFile = File(...)):
    p = fall_ordner(slug)
    # filename sanitizen: "../../x" darf nicht aus der Temp-Datei ausbrechen
    safe_name = Path(file.filename or "").name or "upload"
    daten = upload_lesen(file)
    db.audit(nutzer(request), "dokument-upload", slug, safe_name)
    with tempfile.TemporaryDirectory(prefix="fee_") as td:
        tmp = Path(td) / safe_name
        tmp.write_bytes(daten)
        try:
            result = headroom.run_heavy(ocr.process_document, tmp, p)
            if result.get("ok"):
                fee_graph.save(p)  # Wissensgraph nach neuem Dokument aktualisieren
                # Fristen automatisch aus allen Dokumenten erkennen und eintragen
                from .. import fristen as fee_fristen
                fee_fristen.auto_eintragen(p, slug, db)
        except RuntimeError as e:
            result = {"ok": False, "fehler": str(e)}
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


@router.post("/api/mandates/{slug}/paperless/raus")
def paperless_raus(slug: str, request: Request, name: str = ""):
    """Dokument (ohne Name: das neueste) zusätzlich an Paperless-ngx senden."""
    require_admin(request)
    p = fall_ordner(slug)
    from .. import paperless
    docs = originale(p)
    f = docs.get(name) if name else max(docs.values(), key=lambda d: d.stat().st_mtime,
                                        default=None)
    if not f:
        raise HTTPException(404 if name else 400, "Dokument nicht gefunden")
    db.audit(nutzer(request), "paperless", slug, f.name)
    return paperless.an_paperless_senden(f)


@router.get("/api/mandates/{slug}/dokumente")
def dokumente_liste(slug: str):
    p = fall_ordner(slug)
    docs = sorted(originale(p).values(), key=lambda f: f.stat().st_mtime, reverse=True)
    return [{"name": f.name, "bytes": f.stat().st_size,
             "datum": date.fromtimestamp(f.stat().st_mtime).isoformat(),
             "text": volltext_datei(p, f) is not None} for f in docs]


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
