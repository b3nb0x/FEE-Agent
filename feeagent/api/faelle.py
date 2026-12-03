"""Fälle, Stammdaten, Akte, Notizen, Kontakte, Archiv und Löschen."""
import hashlib
import re
import secrets
import shutil
import sqlite3
import threading
import time
from datetime import date
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .. import agent, analysen, datenschutz, db, sicherung
from .. import graph as fee_graph
from .. import memory as fee_memory
from .gemeinsam import ID, fall_ordner, nutzer, originale, require_admin

router = APIRouter()


class MandateCreate(BaseModel):
    slug: str
    anzeigename: str
    rechtsgebiet: str = ""


@router.get("/api/mandates")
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
            "dokumente": len(originale(agent.mandate_path(slug)))})
    return out


def _rechnung_offen(r: dict) -> bool:
    return r["art"] != "storno" and not r["storniert_durch"] and not r["angerechnet_in"] \
        and r["zahlstatus"] in ("offen", "mahnung")


@router.get("/api/heute")
def heute():
    """Startseite: nur lesen, nur aktive Fälle, dieselben Quellen wie Fälle, Fristen und Abrechnung."""
    jetzt = time.time()
    bis = date.fromtimestamp(jetzt + 7 * 86400).isoformat()
    meta, zuletzt_audit = db.alle_meta(), db.audit_je_fall()
    faelle, dateien_neu, rechnungen = [], 0, []
    for m in agent.list_mandates():
        slug, p = m["slug"], agent.mandate_path(m["slug"])
        name = meta.get(slug, {}).get("anzeigename") or slug
        try:
            zeiten = [f.stat().st_mtime for f in originale(p).values()]
            akte = (p / "MANDAT.md").stat().st_mtime
        except FileNotFoundError:  # gerade archiviert
            continue
        dateien_neu += sum(z >= jetzt - 7 * 86400 for z in zeiten)
        datei_zuletzt = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(max(zeiten + [akte])))
        faelle.append({"slug": slug, "anzeigename": name, "status": meta.get(slug, {}).get("status") or "laufend",
                       "zuletzt": max(datei_zuletzt, zuletzt_audit.get(slug, ""))})
        rechnungen += [{"mandate": slug, "anzeigename": name, "nummer": r["nummer"], "brutto": r["brutto"]}
                       for r in db.rechnungen(slug) if _rechnung_offen(r)]
    aktiv = {f["slug"]: f["anzeigename"] for f in faelle}
    offen = [f for f in db.alle_fristen() if not f["erledigt"] and f["mandate"] in aktiv]
    return {
        "fristen": [{**f, "anzeigename": aktiv[f["mandate"]]} for f in offen if f["datum"] <= bis],
        "ungeprueft": sum(f["text"].startswith("auto:") for f in offen),
        "dateien_neu": dateien_neu,
        "rechnungen": rechnungen,
        "zuletzt": sorted(faelle, key=lambda f: f["zuletzt"], reverse=True)[:6]}


@router.delete("/api/mandates/{slug}")
def delete_mandate(slug: str, request: Request, trotzdem: bool = False):
    """Mandat archivieren (nach _archiv/), nicht löschen – Rechtsdaten."""
    require_admin(request)
    with analysen.fall_sperre:
        p = fall_ordner(slug)
        if db.analyse_aktiv(slug):
            raise HTTPException(409, "In diesem Fall läuft noch eine KI-Analyse. "
                                     "Bitte warten oder abbrechen.")
        offen = sum(not f["erledigt"] for f in db.fristen(slug))
        if offen and not trotzdem:
            raise HTTPException(409, f"{offen} offene Frist(en) in diesem Fall")
        archiv = agent.MANDATE_DIR / "_archiv"
        archiv.mkdir(exist_ok=True)
        ziel = archiv / f"{slug}-{int(time.time())}"
        # Vor dem Verschieben: Schlägt es fehl, bleibt die Freigabe widerrufen
        db.ki_widerrufen(p.name, nutzer(request), "Fall archiviert")
        db.unterschrift_code_beenden(p.name, nutzer(request))
        p.rename(ziel)
    db.portal_widerrufen(slug)
    db.audit(nutzer(request), "mandat-archivieren", slug, str(ziel))
    return {"ok": True, "archiv": str(ziel)}


@router.post("/api/mandates")
def new_mandate(m: MandateCreate, request: Request):
    if not m.slug:
        raise HTTPException(400, "slug fehlt")
    with analysen.fall_sperre:  # vorher darf im neuen Fall keine Analyse starten
        try:
            p = agent.create_mandate(m.slug, m.anzeigename)
        except FileExistsError:
            raise HTTPException(409, "Dieser Kurzname ist schon vergeben "
                                     "(auch archivierte Fälle zählen)")
        db.altdaten_entfernen(p.name)
    db.meta_set(p.name, anzeigename=m.anzeigename.strip()[:100],
                rechtsgebiet=m.rechtsgebiet.strip()[:50])
    db.audit(nutzer(request), "mandat-anlegen", p.name, m.anzeigename)
    return {"ok": True, "slug": p.name, "pfad": str(p)}


class Anfrage(BaseModel):
    # Gleiche Grenzen wie in web/static/js/anfrage.js
    name: str = Field(max_length=100)
    email: str = Field("", max_length=200)
    telefon: str = Field("", max_length=50)
    anliegen: str = Field(max_length=3000)
    hinweis_id: int  # angezeigte Fassung des Datenschutzhinweises


_anfragen: dict = {}  # ip -> Zeitpunkte der letzten Stunde


def _anfrage_erlaubt(ip: str) -> bool:
    """Öffentliches Formular: höchstens 5 Anfragen pro Stunde und Gerät.

    Entfernt dabei auch abgelaufene Einträge anderer Geräte.
    Der Aufrufer hält datenschutz.sperre.
    """
    jetzt = time.time()
    for geraet, alle in list(_anfragen.items()):
        if zeiten := [t for t in alle if t > jetzt - 3600]:
            _anfragen[geraet] = zeiten
        else:
            del _anfragen[geraet]
    if len(_anfragen.get(ip, [])) >= 5:
        return False
    _anfragen.setdefault(ip, []).append(jetzt)
    return True


@router.post("/api/anfrage")
def mandatsanfrage(a: Anfrage, request: Request):
    """Online-Mandatsanfrage (öffentlich, aber nur aus dem LAN) – legt
    ein Mandat 'anfrage-<ts>' an und speichert das Anliegen als Notiz."""
    if not a.name.strip() or not a.anliegen.strip():
        raise HTTPException(400, "Name und Anliegen erforderlich (max. 3000 Zeichen)")
    with datenschutz.sperre:  # Freigabe und Abschalten dürfen nicht dazwischenkommen
        aktiv = db.datenschutz_aktiv()
        if not aktiv:
            raise HTTPException(403, datenschutz.AUS)
        if a.hinweis_id != aktiv["id"]:
            raise HTTPException(409, "Der Datenschutzhinweis wurde geändert. Bitte lies die "
                                     "neue Fassung und sende die Anfrage dann noch einmal.")
        if not _anfrage_erlaubt(request.client.host if request.client else "?"):
            raise HTTPException(429, "Zu viele Anfragen, bitte später erneut versuchen")
        slug = f"anfrage-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
        p = agent.create_mandate(slug, a.name.strip()[:100])
        db.meta_set(slug, anzeigename=a.name.strip()[:100], status="neu")
        db.datenschutz_zuordnen(slug, aktiv["id"])
        fee_memory.add(p, "notiz",
                       f"Mandatsanfrage ({a.email[:200]} / {a.telefon[:50]}): {a.anliegen.strip()}",
                       quelle="webformular")
        # Bewusst ohne den Namen aus der Anfrage
        db.audit("anfrage", "mandatsanfrage", slug, f"Datenschutzhinweis #{aktiv['id']}")
    return {"ok": True, "slug": slug}


@router.get("/api/mandates/{slug}")
def mandate_detail(slug: str):
    p = fall_ordner(slug)
    ctx = ""
    md = p / "MANDAT.md"
    if md.exists():
        ctx = md.read_text(encoding="utf-8")[:8000]
    fristen = ""
    fr = p / "fristen.md"
    if fr.exists():
        fristen = fr.read_text(encoding="utf-8")
    return {"slug": slug, "mandat_md": ctx, "fristen_md": fristen}


class MemoryAdd(BaseModel):
    typ: str
    inhalt: str


@router.post("/api/mandates/{slug}/notes")
def add_note(slug: str, m: MemoryAdd):
    """Handnotiz (Telefonat/Gedanke) zum Mandat – in der DB, mit Datum."""
    p = fall_ordner(slug)
    if m.typ not in ("telefonat", "notiz", "aufgabe"):
        raise HTTPException(400, "Typ ungültig (telefonat|notiz|aufgabe)")
    return fee_memory.add(p, m.typ, m.inhalt, quelle="handnotiz")


@router.get("/api/mandates/{slug}/notes")
def list_notes(slug: str):
    p = fall_ordner(slug)
    return [e for e in fee_memory.all_entries(p) if e["quelle"] == "handnotiz"]


class Kontakt(BaseModel):
    rolle: str   # mandant|gegner|gericht|zeuge|sonstiges
    name: str
    kontakt: str = ""


@router.delete("/api/mandates/{slug}/notes/{note_id}")
def del_note(slug: str, note_id: ID):
    p = fall_ordner(slug)
    db.delete_note(p, note_id)
    return {"ok": True}


@router.get("/api/mandates/{slug}/kontakte")
def kontakte_liste(slug: str):
    fall_ordner(slug)
    return db.kontakte(slug)


@router.post("/api/mandates/{slug}/kontakte")
def kontakt_neu(slug: str, k: Kontakt):
    fall_ordner(slug)
    if k.rolle not in ("mandant", "gegner", "gericht", "zeuge", "sonstiges") \
            or not k.name.strip():
        raise HTTPException(400, "Rolle oder Name ungültig")
    r = db.kontakt_add(slug, k.rolle, k.name.strip(), k.kontakt.strip()[:300])
    if k.rolle in ("gegner", "mandant"):
        r["kollision"] = db.kollisionspruefung(slug, k.name.strip())
    return r


@router.delete("/api/mandates/{slug}/kontakte/{kid}")
def kontakt_weg(slug: str, kid: ID, request: Request):
    fall_ordner(slug)
    db.kontakt_del(kid, slug)
    db.audit(nutzer(request), "kontakt-loeschen", slug, str(kid))
    return {"ok": True}


class Meta(BaseModel):
    aktenzeichen: str | None = None  # None = unverändert, "" = leeren
    bemerkung: str | None = None
    anzeigename: str | None = None
    rechtsgebiet: str | None = None
    status: Literal["neu", "laufend", "wartend", "abgeschlossen"] | None = None


@router.get("/api/mandates/{slug}/meta")
def meta_get(slug: str):
    fall_ordner(slug)
    return db.meta(slug)


@router.post("/api/mandates/{slug}/meta")
def meta_post(slug: str, m: Meta, request: Request):
    require_admin(request)
    fall_ordner(slug)
    laenge = {"bemerkung": 500, "anzeigename": 100}
    db.meta_set(slug, **{k: v.strip()[:laenge.get(k, 50)]
                         for k, v in m.model_dump(exclude_none=True).items()})
    return db.meta(slug)


@router.post("/api/mandates/{slug}/meta/az-auto")
def az_auto(slug: str, request: Request):
    """Aktenzeichen automatisch aus Dokumenten-Volltexten erkennen (Graph)."""
    require_admin(request)
    p = fall_ordner(slug)
    g = fee_graph.build(p)
    az = g.get("nodes", {}).get("aktenzeichen", [])
    if az:
        db.meta_set(slug, aktenzeichen=az[0])
    return {"aktenzeichen": az}


@router.post("/api/mandates/{slug}/kollision")
def kollision_api(slug: str, request: Request, gegner: str = ""):
    """Kollisionsprüfung: Person ist woanders Mandant oder Gegner."""
    require_admin(request)
    return db.kollisionspruefung(slug, gegner)


_akte_lock = threading.Lock()


class Akte(BaseModel):
    text: str
    stand: str  # Prüfsumme der geladenen Fassung


def _akte_lesen(p: Path) -> dict:
    md = p / "MANDAT.md"
    text = md.read_text(encoding="utf-8") if md.exists() else ""
    return {"text": text, "stand": hashlib.sha256(text.encode()).hexdigest()}


@router.get("/api/mandates/{slug}/akte")
def akte_lesen(slug: str):
    return _akte_lesen(fall_ordner(slug))


@router.put("/api/mandates/{slug}/akte")
def akte_speichern(slug: str, a: Akte, request: Request):
    p = fall_ordner(slug)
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
        db.audit(nutzer(request), "akte-geaendert", slug, name)
        return {"ok": True, "stand": _akte_lesen(p)["stand"]}


def _archiv() -> dict:
    """Ordnername → (Mandatsname, Archivierungszeit)."""
    ordner = agent.MANDATE_DIR / "_archiv"
    return {p.name: (m[1], int(m[2])) for p in (ordner.iterdir() if ordner.exists() else ())
            if p.is_dir() and not p.is_symlink()
            and (m := re.fullmatch(r"(.+)-(\d{10,})", p.name))}


@router.get("/api/archiv")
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


@router.delete("/api/archiv/{name}")
def archiv_loeschen(name: str, l: Loeschen, request: Request):
    """Archivierten Fall endgültig löschen. Aktive Fälle nie direkt."""
    require_admin(request)
    # Nicht warten: Das lokale Bauen einer Sicherung kann lange dauern
    if not sicherung.sperre.acquire(blocking=False):
        raise HTTPException(409, "Gerade wird eine Sicherung erstellt oder ein anderer Fall "
                                 "gelöscht. Bitte danach erneut versuchen.")
    try:
        return _endgueltig_loeschen(name, l, request)
    finally:
        sicherung.sperre.release()


def _rechnungssperre(slug: str) -> None:
    # § 14b UStG: acht Jahre ab Ende des Ausstellungsjahres
    frei = max((int(r["datum"][:4]) + 9 for r in db.rechnungen(slug)), default=0)
    if date.today().year < frei:
        raise HTTPException(409, "Der Fall enthält Rechnungen und kann frühestens "
                                 f"ab 01.01.{frei} gelöscht werden (§ 14b UStG)")


@router.post("/api/mandates/{slug}/loeschen")
def fall_loeschen(slug: str, l: Loeschen, request: Request):
    """Aktiven Fall endgültig löschen: erst alle Sperren prüfen, dann archivieren und löschen.
    So bleibt ein abgelehnter Versuch ohne Folgen (kein halb archivierter Fall)."""
    require_admin(request)
    fall_ordner(slug)
    if l.bestaetigung != slug:
        raise HTTPException(400, "Der eingegebene Kurzname stimmt nicht")
    if not sicherung.sperre.acquire(blocking=False):
        raise HTTPException(409, "Gerade wird eine Sicherung erstellt oder ein anderer Fall "
                                 "gelöscht. Bitte danach erneut versuchen.")
    try:
        _rechnungssperre(slug)
        if any(s == slug for s, _ in _archiv().values()):
            raise HTTPException(409, "Im Archiv liegt ein Fall mit demselben Kurznamen. "
                                     "Bitte zuerst diesen im Archiv löschen oder umbenennen.")
        name = Path(delete_mandate(slug, request, trotzdem=True)["archiv"]).name
        try:
            return _endgueltig_loeschen(name, l, request)
        except Exception as fehler:
            if name not in _archiv():  # Daten schon gelöscht, nur Dateien blieben: Meldung stimmt
                raise
            status, grund = (fehler.status_code, fehler.detail) if isinstance(fehler, HTTPException) \
                else (500, "Nichts gelöscht, unerwarteter Fehler")
            try:
                archiv_wiederherstellen(name, request)
            except Exception:
                raise HTTPException(status, f"{grund}. Der Fall liegt jetzt im Archiv und wurde "
                                            "nicht gelöscht.") from fehler
            # Das Archivieren hat sie beendet, das Wiederherstellen bringt sie nicht zurück
            raise HTTPException(status, f"{grund}. Der Fall ist weiter aktiv. KI-Freigabe, Portal-Link "
                                        "und offener Unterschrift-Code wurden dabei beendet.") from fehler
    finally:
        sicherung.sperre.release()


def _endgueltig_loeschen(name: str, l: Loeschen, request: Request) -> dict:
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
    _rechnungssperre(slug)
    kennung = "geloescht-" + secrets.token_hex(4)
    ordner = agent.MANDATE_DIR / "_archiv"
    weg = ordner / f".{kennung}"
    (ordner / name).rename(weg)
    try:
        db.mandat_loeschen(slug, kennung)
    except Exception as e:  # auch OSError: der Ordner darf nie versteckt liegen bleiben
        weg.rename(ordner / name)
        raise HTTPException(500, f"Nichts gelöscht, Datenbankfehler: {e}")
    db.audit(nutzer(request), "mandat-geloescht", kennung, LOESCHGRUND[l.grund])
    try:
        shutil.rmtree(weg)
    except OSError as e:
        raise HTTPException(500, "Datenbankeinträge gelöscht, aber Dateien blieben übrig. "
                                 f"Bitte von Hand löschen: {weg} ({e.strerror})")
    return {"ok": True, "kennung": kennung}


@router.post("/api/archiv/{name}/wiederherstellen")
def archiv_wiederherstellen(name: str, request: Request):
    require_admin(request)
    if name not in (eintraege := _archiv()):
        raise HTTPException(404, "Nicht im Archiv gefunden")
    slug = eintraege[name][0]
    ziel = agent.mandate_path(slug)
    with analysen.fall_sperre:
        if ziel.exists():
            raise HTTPException(409, "Es gibt schon einen aktiven Fall mit diesem Kurznamen")
        # Eine ältere Version kann den Fall ohne Widerruf archiviert haben
        db.ki_widerrufen(slug, nutzer(request), "Fall wiederhergestellt")
        db.unterschrift_code_beenden(slug, nutzer(request))
        (agent.MANDATE_DIR / "_archiv" / name).rename(ziel)
    db.audit(nutzer(request), "mandat-wiederherstellen", slug, name)
    return {"ok": True, "slug": slug}
