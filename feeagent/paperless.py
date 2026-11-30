"""FEE-Agent paperless – Bridge zu Paperless-ngx (lokales Dokumentenarchiv).

Dokumente werden zusätzlich ins Consume-Verzeichnis gelegt; Paperless
übernimmt dort OCR, Archiv und Volltextsuche.

Konfiguration per Env: PAPERLESS_CONSUME (Default /paperless-consume).
"""
import os
import shutil
from pathlib import Path

CONSUME = Path(os.environ.get("PAPERLESS_CONSUME", "/paperless-consume"))


def an_paperless_senden(src: Path) -> dict:
    """Original-Dokument an Paperless-ngx übergeben (Consume-Ordner)."""
    if not CONSUME.exists():
        return {"ok": False, "fehler": f"Consume-Ordner fehlt: {CONSUME} "
                                       "(Volume in docker-compose mounten)"}
    ziel = CONSUME / src.name
    shutil.copy2(src, ziel)
    return {"ok": True, "ziel": str(ziel)}
