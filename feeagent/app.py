"""App zusammensetzen: Schutz, Schnittstellen, Oberfläche."""
from pathlib import Path

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import db, schutz
from .api import (
    abrechnung,
    datenschutz,
    dokumente,
    einstellungen,
    faelle,
    fristen,
    ki,
    paperless,
    portal,
    schriftverkehr,
    sicherung,
    status,
    unterschrift,
    verwaltung,
    zugang,
)

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

db.init()
db.analysen_nach_neustart()

# Swagger-Oberfläche lädt Skripte aus dem Internet – nicht in einer Kanzlei
app = FastAPI(title="F.E.E. Agent", version="1.0.0", docs_url=None, redoc_url=None)

# Zuletzt registriert = ganz außen: Header gelten auch für Fehlerantworten
app.add_middleware(schutz.Groessengrenze)
app.middleware("http")(schutz.guard)
app.middleware("http")(schutz.sicherheits_header)

for modul in (zugang, einstellungen, faelle, fristen, dokumente, ki, abrechnung,
              schriftverkehr, portal, verwaltung, datenschutz, sicherung,
              unterschrift, paperless, status):
    app.include_router(modul.router)


@app.exception_handler(RequestValidationError)
def eingabefehler(request, e):
    """Wie der Standard, aber ohne die Eingaben: Darunter können Passwörter sein."""
    return JSONResponse(status_code=422, content={
        "detail": [{k: f[k] for k in ("type", "loc", "msg")} for f in e.errors()]})


@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")


@app.get("/anfrage")
def anfrage_formular():
    return FileResponse(WEB_DIR / "anfrage.html")


@app.get("/unterschrift")
def unterschrift_seite():
    return FileResponse(WEB_DIR / "unterschrift.html")


app.mount("/static", StaticFiles(directory=WEB_DIR / "static"))
