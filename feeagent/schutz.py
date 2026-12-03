"""Schutz für jede Anfrage: Netz, Herkunft, Größe, Anmeldung, Header."""
import os
from urllib.parse import urlsplit

from fastapi import HTTPException, UploadFile
from fastapi.responses import JSONResponse

from . import auth, netconfig

MAX_UPLOAD = int(os.environ.get("FEE_MAX_UPLOAD_MB", "50")) * 1024 * 1024


UPLOAD_RAHMEN = 1024 * 1024  # Formular-Overhead zusätzlich zur Datei
MAX_ANFRAGE = 64 * 1024  # Anmeldung und öffentliches Formular, ohne Login erreichbar
MAX_JSON = 1024 * 1024  # alles ohne Datei
MAX_AKTE = 2 * 1024 * 1024  # 200.000 Zeichen, als JSON bis zu sechs Bytes je Zeichen


HEADER = {
    # Kein Inline-Code: eingeschleustes HTML kann im Browser nichts ausführen
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
                               "img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
                               "form-action 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",  # Portal-Token steht in der URL
    "Cache-Control": "no-store",
}


LAN = netconfig.lan_info()


# Kein Login nötig: GUI (zeigt selbst das Login-Overlay) und Login-Endpunkt
OFFEN = ("/", "/anfrage", "/api/login", "/api/anfrage", "/api/anfrage/info",
         "/unterschrift", "/api/unterschrift/oeffnen", "/api/unterschrift/absenden",
         "/api/unterschrift/beenden")
OFFENE_PFADE = ("/portal/", "/static/")  # static enthält nur Programmcode


# Mehr darf eine Sitzung nicht, bis das Startpasswort ersetzt ist
MIT_STARTPASSWORT = ("/api/me", "/api/passwort", "/api/logout")


# Ohne Login erreichbar (außer /api/passwort). Beim Absenden kommt das Bild als Base64 dazu.
KLEINE_GRENZEN = {"/api/anfrage": MAX_ANFRAGE, "/api/login": MAX_ANFRAGE,
                  "/api/passwort": MAX_ANFRAGE,
                  "/api/unterschrift/oeffnen": 1024, "/api/unterschrift/beenden": 1024,
                  "/api/unterschrift/absenden": 300 * 1024}


def _grenze(pfad: str) -> int:
    """Die große Grenze gilt nur dort, wo eine Datei hochgeladen wird."""
    grenze = MAX_UPLOAD + UPLOAD_RAHMEN
    if pfad == "/api/kanzleirechnungen" or \
            pfad.startswith("/api/mandates/") and pfad.endswith(("/documents", "/diktat")):
        return grenze
    return min(grenze, KLEINE_GRENZEN.get(pfad, MAX_AKTE if pfad.endswith("/akte") else MAX_JSON))


def _anfrage_fehler(request):
    """Fremde Webseiten und übergroße Anfragen früh abweisen."""
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD", "OPTIONS") and origin and \
            urlsplit(origin).netloc != request.headers.get("host"):
        return JSONResponse(status_code=403, content={"detail": "Fremde Herkunft abgelehnt"})
    laenge = request.headers.get("content-length", "0")
    if not laenge.isdigit() or int(laenge) > _grenze(request.scope["path"]):
        return JSONResponse(status_code=413, content={"detail": "Anfrage ist zu groß"})
    return None


class Groessengrenze:
    """Zählt die empfangenen Bytes, denn bei Chunked fehlt Content-Length.

    Muss innerhalb der http-Middlewares liegen: Sie verpacken Fehler beim Lesen,
    sodass aus 413 sonst 400 wird.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        rest = _grenze(scope["path"])

        async def gezaehlt():
            nonlocal rest
            nachricht = await receive()
            rest -= len(nachricht.get("body", b""))
            if rest < 0:
                raise HTTPException(413, "Anfrage ist zu groß")
            return nachricht

        await self.app(scope, gezaehlt, send)


def upload_lesen(file: UploadFile) -> bytes:
    daten = file.file.read(MAX_UPLOAD + 1)
    if len(daten) > MAX_UPLOAD:
        raise HTTPException(413, f"Datei ist zu groß (max. {MAX_UPLOAD // 1024 ** 2} MB)")
    return daten


async def guard(request, call_next):
    client = request.client.host if request.client else ""
    if not netconfig.client_allowed(client, LAN["ip"]):
        return JSONResponse(status_code=403,
                            content={"detail": "Netzwerk nicht erlaubt"})
    if fehler := _anfrage_fehler(request):
        return fehler
    pfad = request.scope["path"]  # request.url hängt auch vom Host-Header ab
    if pfad not in OFFEN and not pfad.startswith(OFFENE_PFADE):
        sess = auth.session(request.cookies.get("fee_session", ""))
        if not sess:
            return JSONResponse(status_code=401,
                                content={"detail": "Nicht angemeldet"})
        if sess["startpasswort"] and pfad not in MIT_STARTPASSWORT:
            return JSONResponse(status_code=403, content={
                "detail": "Bitte zuerst ein eigenes Passwort festlegen"})
        request.state.user = sess
    return await call_next(request)


async def sicherheits_header(request, call_next):
    resp = await call_next(request)
    for name, wert in HEADER.items():
        resp.headers[name] = wert
    return resp
