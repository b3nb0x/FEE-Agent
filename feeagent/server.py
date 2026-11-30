"""F.E.E. Agent – Web-Server (FastAPI).

Start:  python -m feeagent.server   (oder ./run.sh)
GUI:    http://localhost:8765
"""
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
import urllib.request
from datetime import date
from html import escape
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, Request, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from . import agent
from . import auth
from . import db
from . import graph as fee_graph
from . import headroom
from . import memory as fee_memory
from . import netconfig
from . import ocr

db.init()  # SQLite-DB + Migration alter JSON-Dateien beim Start

BASE = Path(__file__).resolve().parent.parent
WEB_DIR = BASE / "web"
# Einstellungen liegen in der SQLite-DB (~/.config/fee-agent/feeagent.db)
# – überlebt Updates. Alte config.json wird beim ersten Zugriff importiert.

DEFAULT_CONFIG = {
    "endpoint": "http://localhost:8080/v1",
    "model": "local-model",
    "api_key": "",
}

MAX_UPLOAD = int(os.environ.get("FEE_MAX_UPLOAD_MB", "50")) * 1024 * 1024
UPLOAD_RAHMEN = 1024 * 1024  # Formular-Overhead zusätzlich zur Datei

HEADER = {
    # Die GUI nutzt Inline-Skripte, daher 'unsafe-inline'; fremde Quellen,
    # Einbettung in fremde Seiten und Datenabfluss bleiben gesperrt.
    "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                               "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                               "object-src 'none'; base-uri 'none'; form-action 'self'; "
                               "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",  # Portal-Token steht in der URL
    "Cache-Control": "no-store",
}

# Swagger-Oberfläche lädt Skripte aus dem Internet – nicht in einer Kanzlei
app = FastAPI(title="F.E.E. Agent", version="0.4.0", docs_url=None, redoc_url=None)
LAN = netconfig.lan_info()

# Kein Login nötig: GUI (zeigt selbst das Login-Overlay) und Login-Endpunkt
OFFEN = ("/", "/api/login", "/api/anfrage")


def _anfrage_fehler(request):
    """Fremde Webseiten und übergroße Anfragen früh abweisen."""
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD", "OPTIONS") and origin and \
            urlsplit(origin).netloc != request.headers.get("host"):
        return JSONResponse(status_code=403, content={"detail": "Fremde Herkunft abgelehnt"})
    laenge = request.headers.get("content-length", "0")
    if not laenge.isdigit() or int(laenge) > MAX_UPLOAD + UPLOAD_RAHMEN:
        return JSONResponse(status_code=413, content={"detail": "Anfrage ist zu groß"})
    return None


def _upload_lesen(file: UploadFile) -> bytes:
    daten = file.file.read(MAX_UPLOAD + 1)
    if len(daten) > MAX_UPLOAD:
        raise HTTPException(413, f"Datei ist zu groß (max. {MAX_UPLOAD // 1024 ** 2} MB)")
    return daten


@app.middleware("http")
async def guard(request, call_next):
    client = request.client.host if request.client else ""
    if not netconfig.client_allowed(client, LAN["ip"]):
        return JSONResponse(status_code=403,
                            content={"detail": "Netzwerk nicht erlaubt"})
    if fehler := _anfrage_fehler(request):
        return fehler
    if request.url.path not in OFFEN and not request.url.path.startswith("/portal/"):
        sess = auth.session(request.cookies.get("fee_session", ""))
        if not sess:
            return JSONResponse(status_code=401,
                                content={"detail": "Nicht angemeldet"})
        request.state.user = sess
    return await call_next(request)


# Nach guard registriert = weiter außen: Header gelten auch für Fehlerantworten
@app.middleware("http")
async def sicherheits_header(request, call_next):
    resp = await call_next(request)
    for name, wert in HEADER.items():
        resp.headers[name] = wert
    return resp


def require_admin(request) -> dict:
    s = getattr(request.state, "user", None)
    if not s or s["role"] != "admin":
        raise HTTPException(403, "Admin-Rechte erforderlich")
    return s


def _datum_ok(s: str) -> bool:
    """Echtes Kalenderdatum im Format JJJJ-MM-TT (31.02. wird abgelehnt)."""
    try:
        return date.fromisoformat(s).isoformat() == s
    except ValueError:
        return False


def _endpoint_pruefen(url: str) -> None:
    if not netconfig.endpoint_gueltig(url):
        raise HTTPException(400, "Endpoint muss mit http:// oder https:// beginnen")


def _stundensatz(wert) -> float:
    """Stundensatz lesen (auch "120,50"); 0 = nicht gesetzt."""
    try:
        satz = float(str(wert or 0).replace(",", "."))
    except ValueError:
        satz = -1
    if not 0 <= satz <= 10_000:
        raise HTTPException(400, "Stundensatz ungültig (z. B. 120,50)")
    return satz


def load_config() -> dict:
    return db.get_settings(DEFAULT_CONFIG)


def save_config(cfg: dict) -> None:
    db.set_settings(cfg)


# ------------------------------------------------------------------ Modelle

class Settings(BaseModel):
    endpoint: str
    model: str
    api_key: str = ""
    stundensatz: str = ""   # €/h für Rechnungen


class ChatRequest(BaseModel):
    mandate: str
    question: str
    extern_ok: bool = False  # Nutzer hat Übertragung an Cloud-Modell bestätigt


class MandateCreate(BaseModel):
    slug: str
    anzeigename: str
    rechtsgebiet: str = ""


# ------------------------------------------------------------------ API

class LoginRequest(BaseModel):
    username: str
    password: str


class UserRole(BaseModel):
    username: str
    role: str


@app.post("/api/login")
def do_login(l: LoginRequest, request: Request):
    sess = auth.login(l.username, l.password,
                      request.client.host if request.client else "?")
    ip = request.client.host if request.client else "?"
    if not sess:
        # Ohne Benutzername: dort landet versehentlich oft das Passwort
        db.audit("?", "login-fehlgeschlagen", "", ip)
        raise HTTPException(401, "Anmeldung fehlgeschlagen. PC-Konto prüfen, ggf. muss "
                                 "ein Admin es freigeben. Nach 5 Versuchen 5 Minuten Pause.")
    db.audit(sess["user"], "login", "", ip)
    resp = JSONResponse(content={"user": sess["user"], "role": sess["role"]})
    resp.set_cookie("fee_session", sess["token"], httponly=True,
                    samesite="strict", max_age=auth.SITZUNG_S,
                    secure=request.url.scheme == "https")
    return resp


@app.post("/api/logout")
def do_logout(request: Request):
    auth.logout(request.cookies.get("fee_session", ""))
    resp = JSONResponse(content={"ok": True})
    resp.delete_cookie("fee_session")
    return resp


@app.get("/api/me")
def me(request: Request):
    return getattr(request.state, "user",
                   {"user": "", "role": ""})


@app.get("/api/users")
def users_list(request: Request):
    require_admin(request)
    return auth.load_users()


@app.post("/api/users")
def users_register(request: Request, u: UserRole):
    require_admin(request)
    if not auth.register(u.username, u.role):
        raise HTTPException(400, "Nutzer/Rolle ungültig")
    db.audit(_user(request), "nutzer-registrieren", "", f"{u.username}: {u.role}")
    return {"ok": True}


@app.post("/api/users/role")
def users_role(request: Request, u: UserRole):
    require_admin(request)
    if u.role != "admin" and auth.letzter_admin(u.username):
        raise HTTPException(400, "Der letzte Admin kann nicht herabgestuft werden")
    if not auth.set_role(u.username, u.role):
        raise HTTPException(404, "Nutzer nicht gefunden")
    db.audit(_user(request), "nutzer-rolle", "", f"{u.username}: {u.role}")
    return {"ok": True}


@app.post("/api/users/remove")
def users_remove(request: Request, u: UserRole):
    require_admin(request)
    if auth.letzter_admin(u.username):
        raise HTTPException(400, "Der letzte Admin kann nicht entfernt werden")
    if not auth.remove(u.username):
        raise HTTPException(404, "Nutzer nicht gefunden")
    db.audit(_user(request), "nutzer-entfernen", "", u.username)
    return {"ok": True}


@app.get("/api/settings")
def get_settings(request: Request):
    cfg = load_config()
    cfg.pop("kanzlei", None)  # eigener Endpunkt, nur Admins
    cfg["extern"] = netconfig.endpoint_extern(cfg["endpoint"])
    if request.state.user["role"] != "admin":
        cfg["api_key"] = ""
    return cfg


@app.post("/api/test")
def test_verbindung(request: Request, s: Settings):
    """Mini-Chat an den Endpoint – zeigt sofort, ob Token/Modell stimmen."""
    require_admin(request)
    _endpoint_pruefen(s.endpoint)
    try:
        antwort = agent.llm_chat(s.endpoint, s.model or "test",
                                 "Du bist ein Verbindungstest.",
                                 "Antworte nur mit: ok", s.api_key, timeout=30)
        return {"ok": True, "antwort": antwort.strip()[:60]}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "fehler": str(e)[:200]}


@app.post("/api/models")
def list_models(request: Request, s: Settings):
    """Modelle eines OpenAI-kompatiblen Endpoints für die Dropdown-Auswahl."""
    require_admin(request)
    _endpoint_pruefen(s.endpoint)
    url = s.endpoint.rstrip("/") + "/models"
    headers = {}
    if s.api_key:
        headers["Authorization"] = f"Bearer {s.api_key}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.loads(r.read().decode())
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"Endpoint nicht erreichbar: {e}")
    modelle = [m.get("id", "") for m in data.get("data", []) if m.get("id")]
    if not modelle:
        raise HTTPException(502, "Endpoint lieferte keine Modelle")
    return modelle


@app.post("/api/settings")
def set_settings(s: Settings, request: Request):
    require_admin(request)
    _endpoint_pruefen(s.endpoint)
    _stundensatz(s.stundensatz)
    save_config(s.model_dump())
    db.audit(_user(request), "einstellungen", "", urlsplit(s.endpoint).hostname)
    return {"ok": True}


@app.get("/api/mandates")
def mandates():
    offen: dict = {}
    for f in db.alle_fristen():  # nach Datum sortiert
        if not f["erledigt"]:
            offen.setdefault(f["mandate"], []).append(f["datum"])
    meta, out = db.alle_meta(), []
    for m in agent.list_mandates():
        slug = m["slug"]
        d = meta.get(slug, dict.fromkeys(db.META, ""))
        daten = offen.get(slug, [])
        out.append({
            **d, "slug": slug, "anzeigename": d["anzeigename"] or slug,
            "status": d["status"] or ("laufend" if m["status"] == "aktiv" else m["status"]),
            "naechste_frist": daten[0] if daten else m["naechste_frist"],
            "fristen_offen": len(daten),
            "dokumente": len(_originale(agent.mandate_path(slug)))})
    return out


@app.delete("/api/mandates/{slug}")
def delete_mandate(slug: str, request: Request, trotzdem: bool = False):
    """Mandat archivieren (nach _archiv/), nicht löschen – Rechtsdaten."""
    require_admin(request)
    p = agent.mandate_path(slug)
    if not p.exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    offen = sum(not f["erledigt"] for f in db.fristen(slug))
    if offen and not trotzdem:
        raise HTTPException(409, f"{offen} offene Frist(en) in diesem Fall")
    archiv = agent.MANDATE_DIR / "_archiv"
    archiv.mkdir(exist_ok=True)
    ziel = archiv / f"{slug}-{int(time.time())}"
    p.rename(ziel)
    db.portal_widerrufen(slug)
    db.audit(_user(request), "mandat-archivieren", slug, str(ziel))
    return {"ok": True, "archiv": str(ziel)}


@app.post("/api/mandates")
def new_mandate(m: MandateCreate, request: Request):
    if not m.slug:
        raise HTTPException(400, "slug fehlt")
    try:
        p = agent.create_mandate(m.slug, m.anzeigename)
    except FileExistsError:
        raise HTTPException(409, "Dieser Mandatsname ist schon vergeben "
                                 "(auch archivierte Mandate zählen)")
    db.meta_set(p.name, anzeigename=m.anzeigename.strip()[:100],
                rechtsgebiet=m.rechtsgebiet.strip()[:50])
    db.audit(_user(request), "mandat-anlegen", p.name, m.anzeigename)
    return {"ok": True, "slug": p.name, "pfad": str(p)}


def _user(request) -> str:
    return getattr(getattr(request, "state", None), "user", {}).get("user", "?")


class Anfrage(BaseModel):
    name: str
    email: str = ""
    telefon: str = ""
    anliegen: str


_anfragen: dict = {}  # ip -> Zeitpunkte der letzten Stunde
_anfragen_lock = threading.Lock()


def _anfrage_erlaubt(ip: str) -> bool:
    """Öffentliches Formular: höchstens 5 Anfragen pro Stunde und Gerät."""
    with _anfragen_lock:
        jetzt = time.time()
        zeiten = [t for t in _anfragen.get(ip, []) if t > jetzt - 3600]
        erlaubt = len(zeiten) < 5
        _anfragen[ip] = zeiten + [jetzt] if erlaubt else zeiten
        return erlaubt


@app.post("/api/anfrage")
def mandatsanfrage(a: Anfrage, request: Request):
    """Online-Mandatsanfrage (öffentlich, aber nur aus dem LAN) – legt
    ein Mandat 'anfrage-<ts>' an und speichert das Anliegen als Notiz."""
    if not a.name.strip() or not a.anliegen.strip() or len(a.anliegen) > 3000:
        raise HTTPException(400, "Name und Anliegen erforderlich (max. 3000 Zeichen)")
    if not _anfrage_erlaubt(request.client.host if request.client else "?"):
        raise HTTPException(429, "Zu viele Anfragen, bitte später erneut versuchen")
    slug = f"anfrage-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
    p = agent.create_mandate(slug, a.name.strip()[:100])
    db.meta_set(slug, anzeigename=a.name.strip()[:100], status="neu")
    fee_memory.add(p, "notiz",
                   f"Mandatsanfrage ({a.email[:200]} / {a.telefon[:50]}): {a.anliegen.strip()}",
                   quelle="webformular")
    db.audit("anfrage", "mandatsanfrage", slug, a.name)
    return {"ok": True, "slug": slug}


@app.get("/api/mandates/{slug}")
def mandate_detail(slug: str):
    p = agent.mandate_path(slug)
    if not p.exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    ctx = ""
    md = p / "MANDAT.md"
    if md.exists():
        ctx = md.read_text(encoding="utf-8")[:8000]
    fristen = ""
    fr = p / "fristen.md"
    if fr.exists():
        fristen = fr.read_text(encoding="utf-8")
    return {"slug": slug, "mandat_md": ctx, "fristen_md": fristen,
            "pfad": str(p)}


@app.post("/api/mandates/{slug}/documents")
def upload_document(slug: str, request: Request, file: UploadFile = File(...)):
    p = agent.mandate_path(slug)
    if not p.exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    # filename sanitizen: "../../x" darf nicht aus der Temp-Datei ausbrechen
    safe_name = Path(file.filename or "").name or "upload"
    daten = _upload_lesen(file)
    db.audit(_user(request), "dokument-upload", slug, safe_name)
    with tempfile.TemporaryDirectory(prefix="fee_") as td:
        tmp = Path(td) / safe_name
        tmp.write_bytes(daten)
        try:
            result = headroom.run_heavy(ocr.process_document, tmp, p)
            if result.get("ok"):
                fee_graph.save(p)  # Wissensgraph nach neuem Dokument aktualisieren
                # Fristen automatisch aus allen Dokumenten erkennen und eintragen
                from . import fristen as fee_fristen
                fee_fristen.auto_eintragen(p, slug, db)
        except RuntimeError as e:
            result = {"ok": False, "fehler": str(e)}
    if not result.get("ok"):
        return JSONResponse(status_code=422, content=result)
    return result


@app.post("/api/mandates/{slug}/chat")
def chat(slug: str, req: ChatRequest, request: Request):
    p = agent.mandate_path(slug)
    if not p.exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    cfg = load_config()
    extern = netconfig.endpoint_extern(cfg["endpoint"])
    if extern and not req.extern_ok:
        raise HTTPException(409, "Cloud-Modell: Übertragung der Mandatsdaten erst bestätigen")
    db.audit(_user(request), "ki-analyse", slug,
             ("extern: " if extern else "lokal: ") + (urlsplit(cfg["endpoint"]).hostname or ""))
    ctx = ""
    md = p / "MANDAT.md"
    if md.exists():
        ctx = md.read_text(encoding="utf-8")[:8000]
    # Dokumenten-Volltexte als Kontext (max. 3 neueste)
    dok_dir = p / "dokumente"
    if dok_dir.exists():
        for doc in sorted(
                [*dok_dir.glob("*.txt"), *dok_dir.glob("*.csv")],
                key=lambda d: d.stat().st_mtime, reverse=True)[:3]:
            ctx += f"\n\n--- Dokument {doc.stem} ---\n" + \
                doc.read_text(encoding="utf-8", errors="replace")[:6000]
    result = agent.run_workflow(req.question, ctx, cfg,
                                mandate_dir=p)
    return result


class MemoryAdd(BaseModel):
    typ: str
    inhalt: str


@app.post("/api/mandates/{slug}/notes")
def add_note(slug: str, m: MemoryAdd):
    """Handnotiz (Telefonat/Gedanke) zum Mandat – in der DB, mit Datum."""
    p = agent.mandate_path(slug)
    if not p.exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    if m.typ not in ("telefonat", "notiz", "aufgabe"):
        raise HTTPException(400, "Typ ungültig (telefonat|notiz|aufgabe)")
    return fee_memory.add(p, m.typ, m.inhalt, quelle="handnotiz")


@app.get("/api/mandates/{slug}/notes")
def list_notes(slug: str):
    p = agent.mandate_path(slug)
    if not p.exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    return [e for e in fee_memory.all_entries(p) if e["quelle"] == "handnotiz"]



class Kontakt(BaseModel):
    rolle: str   # mandant|gegner|gericht|zeuge|sonstiges
    name: str
    kontakt: str = ""


@app.delete("/api/mandates/{slug}/notes/{note_id}")
def del_note(slug: str, note_id: int):
    p = agent.mandate_path(slug)
    if not p.exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    db.delete_note(p, note_id)
    return {"ok": True}


# ------------------------------------------------------------------ Fristen

class Frist(BaseModel):
    datum: str   # JJJJ-MM-TT
    text: str
    vorfrist_tage: int = 0


@app.get("/api/fristen")
def alle_fristen_api():
    """Wiedervorlage: Fristen über alle Mandate, sortiert."""
    return db.alle_fristen()


@app.get("/api/mandates/{slug}/fristen")
def fristen_liste(slug: str):
    if not agent.mandate_path(slug).exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    return db.fristen(slug)


@app.post("/api/mandates/{slug}/fristen")
def frist_neu(slug: str, f: Frist, request: Request):
    if not agent.mandate_path(slug).exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    if not _datum_ok(f.datum) or not f.text.strip() or not 0 <= f.vorfrist_tage <= 365:
        raise HTTPException(400, "Gültiges Datum (JJJJ-MM-TT), Text und "
                                 "Vorfrist von 0 bis 365 Tagen erforderlich")
    r = db.add_frist_mit_vorfrist(slug, f.datum, f.text.strip()[:500],
                                  f.vorfrist_tage)
    db.audit(_user(request), "frist-anlegen", slug, f"{f.datum} #{r['id']}")
    return r


@app.post("/api/mandates/{slug}/fristen/{fid}/erledigt")
def frist_erledigt(slug: str, fid: int, request: Request):
    if not db.frist_erledigt(fid, slug):
        raise HTTPException(404, "Frist nicht gefunden")
    db.audit(_user(request), "frist-erledigt", slug, f"#{fid}")
    return {"ok": True}


@app.post("/api/mandates/{slug}/fristen/{fid}/oeffnen")
def frist_oeffnen(slug: str, fid: int, request: Request):
    if not db.frist_erledigt(fid, slug, erledigt=False):
        raise HTTPException(404, "Frist nicht gefunden")
    db.audit(_user(request), "frist-wieder-geoeffnet", slug, f"#{fid}")
    return {"ok": True}


@app.put("/api/mandates/{slug}/fristen/{fid}")
def frist_aendern(slug: str, fid: int, f: Frist, request: Request):
    if not _datum_ok(f.datum) or not f.text.strip():
        raise HTTPException(400, "Gültiges Datum (JJJJ-MM-TT) und Text erforderlich")
    alt = db.frist_aendern(fid, slug, f.datum, f.text.strip()[:500])
    if not alt:
        raise HTTPException(404, "Frist nicht gefunden")
    db.audit(_user(request), "frist-aendern", slug,
             f"#{fid}: {alt['datum']} → {f.datum}; vorher: {alt['text']}")
    return {"ok": True}


# ------------------------------------------------------------------ Kontakte

@app.get("/api/mandates/{slug}/kontakte")
def kontakte_liste(slug: str):
    if not agent.mandate_path(slug).exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    return db.kontakte(slug)


@app.post("/api/mandates/{slug}/kontakte")
def kontakt_neu(slug: str, k: Kontakt):
    if not agent.mandate_path(slug).exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    if k.rolle not in ("mandant", "gegner", "gericht", "zeuge", "sonstiges") \
            or not k.name.strip():
        raise HTTPException(400, "Rolle oder Name ungültig")
    r = db.kontakt_add(slug, k.rolle, k.name.strip(), k.kontakt.strip()[:300])
    if k.rolle in ("gegner", "mandant"):
        r["kollision"] = db.kollisionspruefung(slug, k.name.strip())
    return r


@app.delete("/api/mandates/{slug}/kontakte/{kid}")
def kontakt_weg(slug: str, kid: int, request: Request):
    db.kontakt_del(kid, slug)
    db.audit(_user(request), "kontakt-loeschen", slug, str(kid))
    return {"ok": True}


@app.get("/api/mandates/{slug}/graph")
def mandate_graph(slug: str):
    p = agent.mandate_path(slug)
    if not p.exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    return fee_graph.save(p)


@app.get("/api/mandates/{slug}/memory")
def mandate_memory(slug: str, q: str = ""):
    p = agent.mandate_path(slug)
    if not p.exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    if q:
        return fee_memory.search(p, q)
    return fee_memory.all_entries(p)


def mandate_memory_add(slug: str, m: MemoryAdd):
    p = agent.mandate_path(slug)
    if not p.exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    return fee_memory.add(p, m.typ, m.inhalt, quelle="gui")


@app.get("/api/headroom")
def headroom_status():
    return headroom.status()


# ------------------------------------------------------------------ GUI

@app.get("/")
def index():
    # Browser-Cache sperren: die GUI ändert sich mit jedem Update
    return FileResponse(WEB_DIR / "index.html",
                        headers={"Cache-Control": "no-store"})


# ------------------------------------------------------------------ Zeiten

class Zeit(BaseModel):
    datum: str   # JJJJ-MM-TT
    minuten: int
    text: str


@app.get("/api/mandates/{slug}/zeiten")
def zeiten_liste(slug: str):
    if not agent.mandate_path(slug).exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    return {"eintraege": db.zeiten(slug), "summe": db.zeiten_summe(slug)}


@app.post("/api/mandates/{slug}/zeiten")
def zeit_neu(slug: str, z: Zeit):
    if not agent.mandate_path(slug).exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    if not _datum_ok(z.datum) or not z.text.strip() \
            or not (1 <= z.minuten <= 24 * 60):
        raise HTTPException(400, "Datum (JJJJ-MM-TT), Minuten (1-1440) und Text erforderlich")
    return db.zeit_add(slug, z.datum, z.minuten, z.text.strip()[:500])


@app.delete("/api/mandates/{slug}/zeiten/{zid}")
def zeit_weg(slug: str, zid: int):
    db.zeit_del(zid, slug)
    return {"ok": True}


@app.post("/api/mandates/{slug}/zeiten/abrechnen")
def zeiten_abrechnen(slug: str, request: Request):
    """Alle offenen Zeiten als abgerechnet markieren (Rechnungsvorbereitung)."""
    n = db.zeiten_abrechnen(slug)
    db.audit(_user(request), "zeiten-abrechnen", slug, str(n))
    return {"ok": True, "abgerechnet": n, "summe": db.zeiten_summe(slug)}


# ------------------------------------------------------------------ Rechnungen

@app.get("/api/mandates/{slug}/rechnungen")
def rechnungen_liste(slug: str):
    if not agent.mandate_path(slug).exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    return db.rechnungen(slug)


class Kanzlei(BaseModel):
    name: str = Field("", max_length=200)
    strasse: str = Field("", max_length=200)
    plz: str = Field("", max_length=10)
    ort: str = Field("", max_length=100)
    ansprechpartner: str = Field("", max_length=100)
    telefon: str = Field("", max_length=50)
    email: str = Field("", max_length=200)
    iban: str = Field("", max_length=40)
    steuernummer: str = Field("", max_length=30)
    ust_id: str = Field("", max_length=20)
    steuer: Literal["", "19", "klein"] = ""
    zahlungsziel: int = Field(14, ge=0, le=365)


class Empfaenger(BaseModel):
    name: str = Field("", max_length=200)
    strasse: str = Field("", max_length=200)
    plz: str = Field("", max_length=10)
    ort: str = Field("", max_length=100)
    email: str = Field("", max_length=200)
    referenz: str = Field("", max_length=100)  # z. B. Leitweg-ID


def _sauber(m: BaseModel) -> dict:
    """Leerraum vereinheitlichen; Steuerzeichen wären ungültiges XML."""
    return {k: " ".join("".join(z if z.isprintable() else " " for z in v).split())
            if isinstance(v, str) else v for k, v in m.model_dump().items()}


@app.get("/api/kanzlei")
def kanzlei_lesen(request: Request):
    require_admin(request)
    return Kanzlei(**db.kanzlei())


@app.put("/api/kanzlei")
def kanzlei_speichern(k: Kanzlei, request: Request):
    require_admin(request)
    d = _sauber(k)
    d["iban"] = d["iban"].replace(" ", "").upper()
    d["ust_id"] = d["ust_id"].replace(" ", "").upper()
    db.kanzlei_set(d)
    db.audit(_user(request), "kanzleidaten")
    return {"ok": True}


@app.get("/api/mandates/{slug}/empfaenger")
def empfaenger_lesen(slug: str):
    _mandat(slug)
    return Empfaenger(**db.empfaenger(slug))


@app.put("/api/mandates/{slug}/empfaenger")
def empfaenger_speichern(slug: str, e: Empfaenger, request: Request):
    require_admin(request)
    _mandat(slug)
    db.empfaenger_set(slug, _sauber(e))
    db.audit(_user(request), "rechnungsempfaenger", slug)
    return {"ok": True}


class RechnungNeu(BaseModel):
    stundensatz: float | str = ""  # leer = Wert aus den Einstellungen


@app.post("/api/mandates/{slug}/rechnungen")
def rechnung_neu(slug: str, request: Request, neu: RechnungNeu | None = None):
    """Rechnung aus abgerechneten, noch nicht fakturierten Zeiten erstellen."""
    require_admin(request)
    if not agent.mandate_path(slug).exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    stundensatz = _stundensatz((neu and neu.stundensatz)
                               or load_config().get("stundensatz"))
    if stundensatz <= 0:
        raise HTTPException(400, "Erst einen Stundensatz eingeben oder in den "
                                 "Einstellungen festlegen")
    from . import xrechnung
    kanzlei, empfaenger = db.kanzlei(), db.empfaenger(slug)
    if fehlt := xrechnung.fehler(kanzlei, empfaenger):
        raise HTTPException(400, "Rechnung nicht möglich. " + "; ".join(fehlt))
    r = db.rechnung_erstellen(slug, stundensatz, kanzlei, empfaenger)
    if not r:
        raise HTTPException(400, "Keine offenen (abgerechneten) Zeiten vorhanden")
    db.audit(_user(request), "rechnung-erstellen", slug, r["nummer"])
    return r


@app.get("/api/mandates/{slug}/rechnungen/{rid}")
def rechnung_detail(slug: str, rid: int):
    r = db.rechnung(rid, slug)
    if not r:
        raise HTTPException(404, "Rechnung nicht gefunden")
    return r


# ------------------------------------------------------------------ Vorlagen

class Vorlage(BaseModel):
    name: str
    text: str


@app.get("/api/vorlagen")
def vorlagen_liste():
    return db.vorlagen()


@app.post("/api/vorlagen")
def vorlage_speichern_api(request: Request, v: Vorlage):
    require_admin(request)
    if not v.name.strip() or not v.text.strip():
        raise HTTPException(400, "Name und Text erforderlich")
    db.vorlage_speichern(v.name.strip()[:100], v.text[:5000])
    return {"ok": True}


@app.delete("/api/vorlagen/{name}")
def vorlage_weg(name: str, request: Request):
    require_admin(request)
    db.vorlage_weg(name)
    return {"ok": True}


# ------------------------------------------------------------------ Druckansicht

@app.get("/api/mandates/{slug}/rechnungen/{rid}/druck")
def rechnung_druck(slug: str, rid: str):
    """Druckoptimierte Rechnung (Browser-Druck → PDF speichern)."""
    r = db.rechnung(int(rid), slug)
    if not r:
        raise HTTPException(404, "Rechnung nicht gefunden")
    d = r["daten"]
    if not d:
        raise HTTPException(409, "Alte Rechnung ohne Pflichtangaben: bitte neu klären")
    from . import xrechnung
    k, e = d["kanzlei"], d["empfaenger"]

    def de(tag):
        return date.fromisoformat(tag).strftime("%d.%m.%Y")

    def euro(x):
        return f"{x:,.2f} €".translate(str.maketrans(",.", ".,"))

    pos = "".join(
        f"<tr><td>{de(p['datum'])}</td><td>{escape(p['text'])}</td>"
        f"<td class='r'>{p['minuten']}</td><td class='r'>{euro(p['betrag'])}</td></tr>"
        for p in d["positionen"])
    steuer = (f"<tr><td colspan='3'>zzgl. 19 % Umsatzsteuer</td><td class='r'>{euro(d['ust'])}</td></tr>"
              if k["steuer"] == "19" else
              f"<tr><td colspan='4'>{escape(xrechnung.KLEIN)}</td></tr>")
    nummern = " · ".join(f"{t}: {escape(k[f])}" for f, t in
                         (("steuernummer", "Steuernummer"), ("ust_id", "USt-IdNr.")) if k.get(f))
    html = f"""<!DOCTYPE html><html lang="de"><head><meta charset="utf-8">
<title>Rechnung {escape(r['nummer'])}</title>
<style>body{{font-family:Georgia,serif;max-width:700px;margin:40px auto;color:#111}}
h1{{font-size:20px;border-bottom:2px solid #111}} table{{width:100%;border-collapse:collapse;font-size:14px}}
td,th{{padding:6px;border-bottom:1px solid #ccc;text-align:left}} .r{{text-align:right}}
.summe{{font-weight:bold;font-size:16px;border-top:2px solid #111}}
.klein{{font-size:12px}}</style></head>
<body onload="window.print()">
<p class="klein">{escape(k['name'])} · {escape(k['strasse'])} · {escape(k['plz'])} {escape(k['ort'])}</p>
<p>{escape(e['name'])}<br>{escape(e['strasse'])}<br>{escape(e['plz'])} {escape(e['ort'])}</p>
<h1>Rechnung {escape(r['nummer'])}</h1>
<p>Rechnungsdatum: {de(r['datum'])}<br>Leistungszeitraum: {de(d['von'])} bis {de(d['bis'])}<br>
Stundensatz (netto): {euro(r['stundensatz'])}</p>
<table><tr><th>Datum</th><th>Leistung</th><th class="r">Minuten</th><th class="r">Betrag</th></tr>{pos}
<tr><td colspan="3">Nettobetrag</td><td class="r">{euro(d['netto'])}</td></tr>{steuer}
<tr class="summe"><td colspan="3">Rechnungsbetrag</td><td class="r">{euro(d['brutto'])}</td></tr></table>
<p>Zahlbar bis {de(d['faellig'])} auf IBAN {escape(k['iban'])}, Verwendungszweck {escape(r['nummer'])}.</p>
<p class="klein">{escape(k['ansprechpartner'])} · {escape(k['telefon'])} · {escape(k['email'])}<br>{nummern}</p>
</body></html>"""
    from fastapi.responses import HTMLResponse
    return HTMLResponse(html)


# ------------------------------------------------------------------ Portal

@app.post("/api/mandates/{slug}/portal")
def portal_link(request: Request, slug: str):
    """Portal-Link für ein Mandat erzeugen (Admin)."""
    require_admin(request)
    if not agent.mandate_path(slug).exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    token, bis = db.portal_token(slug)
    gueltig_bis = date.fromtimestamp(bis).isoformat()
    db.audit(_user(request), "portal-link", slug, f"gültig bis {gueltig_bis}")
    return {"ok": True, "url": f"/portal/{token}", "gueltig_bis": gueltig_bis}


@app.delete("/api/mandates/{slug}/portal")
def portal_sperren(slug: str, request: Request):
    require_admin(request)
    db.portal_widerrufen(slug)
    db.audit(_user(request), "portal-widerrufen", slug)
    return {"ok": True}


@app.get("/portal/{token}")
def portal(token: str):
    """Read-only Statusseite für den Mandanten (ohne Login)."""
    from fastapi.responses import HTMLResponse
    slug = db.portal_mandat(token)
    if not slug:
        return HTMLResponse("<h1>Link ungültig</h1>", status_code=404)
    p = agent.mandate_path(slug)
    if not p.exists():
        return HTMLResponse("<h1>Link ungültig</h1>", status_code=404)
    fristen = db.fristen(slug)
    # Nur für Mandanten Bestimmtes: keine Notizen, keine Vorfristen, keine
    # ungeprüften Auto-Fristen (enthalten Dokumentauszüge)
    offen = [f for f in fristen if not f["erledigt"]
             and not f["text"].startswith(("auto:", "⏰ Vorfrist"))]
    mand = p / "MANDAT.md"
    treffer = re.search(r"^## Sachverhalt[ \t]*\n(.*?)(?=^#{1,2} |\Z)",
                        mand.read_text(encoding="utf-8") if mand.exists() else "",
                        re.M | re.S)
    sachverhalt = treffer[1].strip()[:1500] if treffer else ""
    fr_rows = "".join(
        f"<tr class='{'ueber' if f['ueberfaellig'] else ''}'><td>{f['datum']}</td>"
        f"<td>{'⚠️ ' if f['ueberfaellig'] else ''}{escape(f['text'])}</td></tr>"
        for f in offen) or "<tr><td colspan=2>Keine offenen Fristen</td></tr>"
    html = f"""<!DOCTYPE html><html lang="de"><head><meta charset="utf-8">
<title>Mandat {escape(slug)}</title>
<style>body{{font-family:Georgia,serif;max-width:700px;margin:40px auto;color:#111}}
h1{{font-size:20px;border-bottom:2px solid #111}} h2{{font-size:16px;margin-top:28px}}
table{{width:100%;border-collapse:collapse;font-size:14px}}
td,th{{padding:6px;border-bottom:1px solid #ccc;text-align:left}}
.ueber{{background:#fde8e8}} .hinweis{{color:#666;font-size:12px;margin-top:30px}}
pre{{white-space:pre-wrap;font-size:13px}}</style></head>
<body>
<h1>Mandat: {escape(slug)}</h1>
<h2>Sachverhalt</h2><pre>{escape(sachverhalt)}</pre>
<h2>Offene Fristen</h2><table>{fr_rows}</table>
<p class="hinweis">Die Fristenliste ist möglicherweise nicht vollständig. Diese Seite zeigt einen Auszug Ihres Mandats und ist keine
Rechtsberatung im Sinne des RDG. Bei Fristen: bitte umgehend Kontakt aufnehmen.</p>
</body></html>"""
    return HTMLResponse(html)


# ------------------------------------------------------------------ RVG

class RvgRequest(BaseModel):
    streitwert: float
    satz: float
    ust: bool = False


@app.post("/api/rvg")
def rvg_rechnen(r: RvgRequest):
    """Gebührenrechner nach § 13 RVG (Stand 2025)."""
    from . import rvg as fee_rvg
    g = fee_rvg.gebuehr(r.streitwert, r.satz)
    if not g:
        raise HTTPException(400, "Streitwert muss über 0 und höchstens 30.000.000 € "
                                 "sein (§ 22 Abs. 2 RVG), Satz über 0 und höchstens 10")
    if not r.ust:
        del g["betrag_inkl_ust"]
    return g


# ------------------------------------------------------------------ Meta/Termine/Zahlung

class Meta(BaseModel):
    aktenzeichen: str | None = None  # None = unverändert, "" = leeren
    bemerkung: str | None = None
    anzeigename: str | None = None
    rechtsgebiet: str | None = None
    status: Literal["neu", "laufend", "wartend", "abgeschlossen"] | None = None


class Termin(BaseModel):
    mandate: str = ""
    datum: str
    uhrzeit: str = ""
    titel: str


@app.get("/api/mandates/{slug}/meta")
def meta_get(slug: str):
    if not agent.mandate_path(slug).exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    return db.meta(slug)


@app.post("/api/mandates/{slug}/meta")
def meta_post(slug: str, m: Meta, request: Request):
    require_admin(request)
    if not agent.mandate_path(slug).exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    laenge = {"bemerkung": 500, "anzeigename": 100}
    db.meta_set(slug, **{k: v.strip()[:laenge.get(k, 50)]
                         for k, v in m.model_dump(exclude_none=True).items()})
    return db.meta(slug)


@app.post("/api/mandates/{slug}/meta/az-auto")
def az_auto(slug: str, request: Request):
    """Aktenzeichen automatisch aus Dokumenten-Volltexten erkennen (Graph)."""
    require_admin(request)
    p = agent.mandate_path(slug)
    if not p.exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    g = fee_graph.build(p)
    az = g.get("nodes", {}).get("aktenzeichen", [])
    if az:
        db.meta_set(slug, aktenzeichen=az[0])
    return {"aktenzeichen": az}


@app.get("/api/termine")
def termine_api(bis: str = "2100-12-31", mandate: str = ""):
    return db.termine_bis(bis, mandate or None)


@app.post("/api/termine")
def termin_api(t: Termin):
    if not _datum_ok(t.datum) or not t.titel.strip() or \
            not re.fullmatch(r"(([01]?\d|2[0-3]):[0-5]\d)?", t.uhrzeit):
        raise HTTPException(400, "Datum (JJJJ-MM-TT), gültige Uhrzeit (HH:MM oder leer) "
                                 "und Titel erforderlich")
    if t.uhrzeit:
        t.uhrzeit = t.uhrzeit.zfill(5)  # "9:30" → "09:30", sonst falsch sortiert
    if t.mandate and not agent.mandate_path(t.mandate).exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    return db.termin_add(t.mandate or None, t.datum, t.uhrzeit[:5], t.titel.strip()[:200])


@app.delete("/api/termine/{tid}")
def termin_del_api(tid: int):
    db.termin_del(tid)
    return {"ok": True}


@app.post("/api/mandates/{slug}/rechnungen/{rid}/zahlung")
def zahlung_api(slug: str, rid: int, request: Request, status: str = "bezahlt", gezahlt_am: str = ""):
    require_admin(request)
    if status not in ("offen", "bezahlt", "mahnung") or \
            (gezahlt_am and not _datum_ok(gezahlt_am)):
        raise HTTPException(400, "Status (offen|bezahlt|mahnung) oder Datum ungültig")
    if not db.rechnung(rid, slug):
        raise HTTPException(404, "Rechnung nicht gefunden")
    db.rechnung_zahlstatus(rid, slug, status, (gezahlt_am or time.strftime("%Y-%m-%d"))
                           if status == "bezahlt" else "")
    db.audit(_user(request), f"zahlung-{status}", slug, f"R{rid}")
    return db.rechnung(rid, slug)


# ------------------------------------------------------------------ beA-Bridge

class BeaEntwurf(BaseModel):
    titel: str
    text: str
    empfaenger: str = ""


@app.post("/api/mandates/{slug}/bea/outbox")
def bea_outbox_neu(slug: str, b: BeaEntwurf, request: Request):
    """beA-Postausgang-Entwurf anlegen (zum beA-Client senden)."""
    require_admin(request)
    p = agent.mandate_path(slug)
    if not p.exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    from . import bea
    meta = db.meta(slug)
    return bea.entwurf_erstellen(p, b.titel, b.text, b.empfaenger,
                                 meta.get("aktenzeichen", ""))


@app.get("/api/mandates/{slug}/bea/outbox")
def bea_outbox_liste(slug: str):
    p = agent.mandate_path(slug)
    if not p.exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    from . import bea
    return bea.outbox_liste(p)


@app.post("/api/mandates/{slug}/bea/inbox")
def bea_inbox(slug: str, request: Request):
    """beA-Posteingang des beA-Clients importieren (~/bea-inbox/)."""
    require_admin(request)
    p = agent.mandate_path(slug)
    if not p.exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    from . import bea, fristen as fee_fristen
    r = bea.posteingang_importieren(p)
    if r.get("ok") and r.get("neu"):
        r["fristen_neu"] = fee_fristen.auto_eintragen(p, slug, db)
    return r


# ------------------------------------------------------------------ Suche/Export/Kollision

@app.get("/api/suche")
def suche_api(q: str = ""):
    """Globale Volltextsuche über alle Mandats-Dokumente + DB-Einträge."""
    if len(q) < 3:
        return []
    rx = re.compile(re.escape(q), re.I)
    aktiv = [m["slug"] for m in agent.list_mandates()]  # ohne Archiv
    treffer = [{"mandate": m, "datei": art, "kontext": text[:200]}
               for m, art, text in db.suche(q) if m in aktiv][:25]
    for mandate in aktiv:
        ordner = agent.mandate_path(mandate)
        for txt in [ordner / "MANDAT.md", *sorted((ordner / "dokumente").glob("*.txt")),
                    *sorted((ordner / "dokumente").glob("*.csv"))]:
            try:
                inhalt = txt.read_text(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                continue
            for m in rx.finditer(inhalt):
                treffer.append({"mandate": mandate, "datei": txt.name,
                                "kontext": inhalt[max(0, m.start()-80):m.end()+80].replace("\n", " ")})
                if len(treffer) >= 50:
                    return treffer
    return treffer


@app.get("/api/export")
def export_api(request: Request):
    """Vollständiger Datenexport (offenes Format: JSON + Mandatsordner als ZIP-Pfad)."""
    require_admin(request)
    with db.conn() as c:
        daten = {}
        for t in ("settings", "users", "fristen", "kontakte", "zeiten",
                  "rechnungen", "vorlagen", "memory", "portal", "termine", "mandate_meta", "empfaenger", "audit"):
            cols = [r[1] for r in c.execute(f"PRAGMA table_info({t})")]
            daten[t] = [dict(zip(cols, row)) for row in c.execute(f"SELECT * FROM {t}")]
    # Zugangsdaten gehören nicht in eine Exportdatei
    daten["settings"] = [s for s in daten["settings"] if s["key"] != "api_key"]
    for p in daten["portal"]:
        del p["token"]
    db.audit(_user(request), "datenexport")
    return {"export_datum": time.strftime("%Y-%m-%d %H:%M"),
            "mandatsverzeichnis": str(agent.MANDATE_DIR), "daten": daten}


@app.post("/api/mandates/{slug}/kollision")
def kollision_api(slug: str, request: Request, gegner: str = ""):
    """Kollisionsprüfung: Person ist woanders Mandant oder Gegner."""
    require_admin(request)
    return db.kollisionspruefung(slug, gegner)


@app.get("/api/audit")
def audit_api(request: Request, mandate: str = ""):
    if not mandate:
        require_admin(request)
    return db.audit_liste(mandate)


# ------------------------------------------------------------------ XRechnung

@app.get("/api/mandates/{slug}/rechnungen/{rid}/xrechnung")
def xrechnung_api(slug: str, rid: int):
    """Rechnung im Format XRechnung 3.0 (CII), noch nicht mit KoSIT geprüft."""
    from . import xrechnung
    r = db.rechnung(int(rid), slug)
    if not r:
        raise HTTPException(404, "Rechnung nicht gefunden")
    if not r["daten"]:
        raise HTTPException(409, "Alte Rechnung ohne Pflichtangaben: keine E-Rechnung möglich")
    if not r["daten"]["empfaenger"].get("email"):
        raise HTTPException(409, "Für die E-Rechnung fehlte beim Erstellen die E-Mail "
                                 "des Empfängers")
    return Response(xrechnung.xml(r), media_type="application/xml",
                    headers={"Content-Disposition":
                             f'attachment; filename="{r["nummer"]}-xrechnung-ungeprueft.xml"'})


# ------------------------------------------------------------------ Diktat

@app.post("/api/mandates/{slug}/diktat")
def diktat_api(slug: str, file: UploadFile = File(...)):
    """Audio-Diktat transkribieren (whisper CLI, falls installiert)."""
    p = agent.mandate_path(slug)
    if not p.exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    import subprocess
    if not shutil.which("whisper"):
        return JSONResponse(status_code=422, content={
            "ok": False, "fehler": "whisper nicht installiert – "
            "pip install openai-whisper oder faster-whisper ins .venv"})
    # Audio und Abschrift sind vertraulich: Ordner wird immer komplett gelöscht
    with tempfile.TemporaryDirectory(prefix="fee_") as td:
        tmp = Path(td) / ("diktat" + (Path(file.filename or "").suffix or ".wav"))
        tmp.write_bytes(_upload_lesen(file))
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


# ------------------------------------------------------------------ Paperless

@app.post("/api/mandates/{slug}/paperless/raus")
def paperless_raus(slug: str, request: Request):
    """Neuestes Dokument des Mandats zusätzlich an Paperless-ngx senden."""
    require_admin(request)
    p = agent.mandate_path(slug)
    if not p.exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    from . import paperless
    docs = sorted((d for d in (p / "eingang").glob("*") if d.is_file()),
                  key=lambda d: d.stat().st_mtime)
    if not docs:
        raise HTTPException(400, "Keine Dokumente im eingang/-Ordner")
    return paperless.an_paperless_senden(docs[-1])


# ------------------------------------------------------------------ Dokumente

def _mandat(slug: str) -> Path:
    p = agent.mandate_path(slug)
    if not p.exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    return p


def _originale(p: Path) -> dict:
    """Name → Datei. Zugriff nur über diese Liste, nie über einen Pfad vom Client."""
    return {f.name: f for f in (p / "eingang").glob("*")
            if f.is_file() and not f.is_symlink()}


def _volltext(p: Path, original: Path) -> Path | None:
    return next((t for e in (".txt", ".csv")
                 if (t := p / "dokumente" / (original.stem + e)).is_file()), None)


@app.get("/api/mandates/{slug}/dokumente")
def dokumente_liste(slug: str):
    p = _mandat(slug)
    docs = sorted(_originale(p).values(), key=lambda f: f.stat().st_mtime, reverse=True)
    return [{"name": f.name, "bytes": f.stat().st_size,
             "datum": date.fromtimestamp(f.stat().st_mtime).isoformat(),
             "text": _volltext(p, f) is not None} for f in docs]


@app.get("/api/mandates/{slug}/dokumente/{name}")
def dokument_laden(slug: str, name: str, request: Request):
    f = _originale(_mandat(slug)).get(name)
    if not f:
        raise HTTPException(404, "Dokument nicht gefunden")
    db.audit(_user(request), "dokument-abruf", slug, name)
    # Immer Download, nie im Browser anzeigen: HTML/SVG könnte Skripte enthalten
    return FileResponse(f, media_type="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}"})


@app.get("/api/mandates/{slug}/dokumente/{name}/text")
def dokument_text(slug: str, name: str, request: Request):
    p = _mandat(slug)
    f = _originale(p).get(name)
    t = _volltext(p, f) if f else None
    if not t:
        raise HTTPException(404, "Kein Text vorhanden")
    db.audit(_user(request), "dokument-abruf", slug, f"{name} (Text)")
    return {"text": t.read_text(encoding="utf-8", errors="replace")}


# ------------------------------------------------------------------ Akte (MANDAT.md)

_akte_lock = threading.Lock()


class Akte(BaseModel):
    text: str
    stand: str  # Prüfsumme der geladenen Fassung


def _akte_lesen(p: Path) -> dict:
    md = p / "MANDAT.md"
    text = md.read_text(encoding="utf-8") if md.exists() else ""
    return {"text": text, "stand": hashlib.sha256(text.encode()).hexdigest()}


@app.get("/api/mandates/{slug}/akte")
def akte_lesen(slug: str):
    return _akte_lesen(_mandat(slug))


@app.put("/api/mandates/{slug}/akte")
def akte_speichern(slug: str, a: Akte, request: Request):
    p = _mandat(slug)
    if not a.text.strip() or len(a.text) > 200_000:
        raise HTTPException(400, "Text fehlt oder ist zu lang (max. 200.000 Zeichen)")
    with _akte_lock:
        alt = _akte_lesen(p)
        if alt["stand"] != a.stand:
            raise HTTPException(409, "Die Akte wurde inzwischen geändert. Deinen Text "
                                     "kopieren, Seite neu laden und zusammenführen.")
        # Vorherige Fassung aufheben, dann atomar ersetzen
        versionen = p / "versionen"
        versionen.mkdir(exist_ok=True)
        name = f"MANDAT-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}.md"
        (versionen / name).write_text(alt["text"], encoding="utf-8")
        tmp = p / ".MANDAT.md.neu"
        tmp.write_text(a.text, encoding="utf-8")
        tmp.replace(p / "MANDAT.md")
        db.audit(_user(request), "akte-geaendert", slug, name)
        return {"ok": True, "stand": _akte_lesen(p)["stand"]}


# ------------------------------------------------------------------ Archiv

def _archiv() -> dict:
    """Ordnername → (Mandatsname, Archivierungszeit)."""
    ordner = agent.MANDATE_DIR / "_archiv"
    return {p.name: (m[1], int(m[2])) for p in (ordner.iterdir() if ordner.exists() else ())
            if p.is_dir() and not p.is_symlink()
            and (m := re.fullmatch(r"(.+)-(\d{10,})", p.name))}


@app.get("/api/archiv")
def archiv_liste(request: Request):
    require_admin(request)
    meta = db.alle_meta()
    return [{"name": n, "slug": s, "datum": date.fromtimestamp(t).isoformat(),
             "anzeigename": meta.get(s, {}).get("anzeigename") or s,
             # Richtwert nach § 50 BRAO, gerechnet ab der Archivierung
             "richtwert": f"{date.fromtimestamp(t).year + 7}-01-01"}
            for n, (s, t) in sorted(_archiv().items(), key=lambda e: -e[1][1])]


LOESCHGRUND = {"test": "Test- oder Fehlanlage",
               "geprueft": "Aufbewahrungspflichten geprüft, keine steht entgegen"}


class Loeschen(BaseModel):
    bestaetigung: str  # Fallname, exakt eingetippt
    grund: Literal["test", "geprueft"]


@app.delete("/api/archiv/{name}")
def archiv_loeschen(name: str, l: Loeschen, request: Request):
    """Archivierten Fall endgültig löschen. Aktive Fälle nie direkt."""
    require_admin(request)
    eintraege = _archiv()
    if name not in eintraege:
        raise HTTPException(404, "Nicht im Archiv gefunden")
    slug = eintraege[name][0]
    if l.bestaetigung != slug:
        raise HTTPException(400, "Der eingegebene Fallname stimmt nicht")
    # DB-Einträge hängen am Namen: bei Doppelungen wären andere Fälle betroffen
    if agent.mandate_path(slug).exists() or \
            sum(s == slug for s, _ in eintraege.values()) > 1:
        raise HTTPException(409, "Es gibt mehrere Fälle mit diesem Namen")
    # § 14b UStG: acht Jahre ab Ende des Ausstellungsjahres
    frei = max((int(r["datum"][:4]) + 9 for r in db.rechnungen(slug)), default=0)
    if date.today().year < frei:
        raise HTTPException(409, "Der Fall enthält Rechnungen und kann frühestens "
                                 f"ab 01.01.{frei} gelöscht werden (§ 14b UStG)")
    kennung = "geloescht-" + secrets.token_hex(4)
    ordner = agent.MANDATE_DIR / "_archiv"
    weg = ordner / f".{kennung}"
    (ordner / name).rename(weg)
    try:
        db.mandat_loeschen(slug, kennung)
    except sqlite3.Error as e:
        weg.rename(ordner / name)
        raise HTTPException(500, f"Nichts gelöscht, Datenbankfehler: {e}")
    db.audit(_user(request), "mandat-geloescht", kennung, LOESCHGRUND[l.grund])
    try:
        shutil.rmtree(weg)
    except OSError as e:
        raise HTTPException(500, "Datenbankeinträge gelöscht, aber Dateien blieben übrig. "
                                 f"Bitte von Hand löschen: {weg} ({e.strerror})")
    return {"ok": True, "kennung": kennung}


@app.post("/api/archiv/{name}/wiederherstellen")
def archiv_wiederherstellen(name: str, request: Request):
    require_admin(request)
    if name not in (eintraege := _archiv()):
        raise HTTPException(404, "Nicht im Archiv gefunden")
    slug = eintraege[name][0]
    ziel = agent.mandate_path(slug)
    if ziel.exists():
        raise HTTPException(409, "Es gibt schon ein aktives Mandat mit diesem Namen")
    (agent.MANDATE_DIR / "_archiv" / name).rename(ziel)
    db.audit(_user(request), "mandat-wiederherstellen", slug, name)
    return {"ok": True, "slug": slug}


# ------------------------------------------------------------------ Kalender/Sicherung

@app.get("/api/kalender.ics")
def kalender_api(request: Request):
    from . import kalender
    db.audit(_user(request), "kalender-export")
    return Response(
        kalender.ics([f for f in db.alle_fristen() if not f["erledigt"]],
                     db.termine_bis("9999-12-31")),
        media_type="text/calendar",
        headers={"Content-Disposition": 'attachment; filename="fee-agent.ics"'})


class Sicherung(BaseModel):
    passwort: str = Field("", max_length=200)


@app.post("/api/sicherung")
def sicherung_api(request: Request, s: Sicherung | None = None):
    require_admin(request)
    passwort = s.passwort if s else ""
    if passwort and (len(passwort) < 12 or not passwort.isprintable()):
        raise HTTPException(400, "Passwort: mindestens 12 druckbare Zeichen")
    from . import sicherung
    try:
        r = sicherung.erstellen(agent.MANDATE_DIR, passwort)
    except (OSError, RuntimeError) as e:
        raise HTTPException(500, f"Sicherung fehlgeschlagen: {e}")
    db.audit(_user(request), "sicherung", "", r["datei"])
    return r


# Muss am Dateiende stehen: main() blockiert, spätere Routen gäbe es sonst nicht

async def _server_gemeinsam(configs: list) -> None:
    """Mehrere Ports, ein Prozess (gemeinsame Sitzungen). Endet einer, enden alle."""
    import asyncio
    import uvicorn
    server = [uvicorn.Server(c) for c in configs]
    tasks = [asyncio.create_task(s.serve()) for s in server]
    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for s in server:
        s.should_exit = True
    await asyncio.gather(*tasks)


def main():
    import uvicorn
    port = int(os.environ.get("FEE_AGENT_PORT", "8765"))
    cert, key = os.environ.get("FEE_TLS_CERT"), os.environ.get("FEE_TLS_KEY")
    if cert or key:
        # Unverschlüsselt nur auf diesem Rechner, im Netzwerk nur HTTPS
        import asyncio
        tls_port = int(os.environ.get("FEE_TLS_PORT", "8766"))
        print(f"Dieser Rechner: http://localhost:{port}  ·  Netzwerk: "
              f"https://{LAN['ip']}:{tls_port}")
        asyncio.run(_server_gemeinsam([
            uvicorn.Config(app, host="127.0.0.1", port=port),
            uvicorn.Config(app, host=os.environ.get("FEE_BIND", "0.0.0.0"), port=tls_port,
                           ssl_certfile=cert or "", ssl_keyfile=key or "")]))
        return
    # Standard: alle Interfaces, Zugriff regelt die Middleware (Subnetz-Sperre).
    # FEE_BIND=127.0.0.1 beschränkt den Zugriff auf diesen Rechner.
    print(f"GUI im Netzwerk: http://{LAN['ip']}:{port}  (Subnetz {LAN['subnetz']})")
    uvicorn.run(app, host=os.environ.get("FEE_BIND", "0.0.0.0"), port=port)


if __name__ == "__main__":
    main()
