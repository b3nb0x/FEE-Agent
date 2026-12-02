"""Unterschriften: öffentliche Seite nur mit Code, Verwaltung im Fall, Texte nur für Admins."""
import base64
import time
from html import escape
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, StringConstraints

from .. import agent, analysen, datenschutz, db, unterschrift
from .faelle import _archiv
from .gemeinsam import fall_ordner, nutzer, require_admin, sauber

router = APIRouter()

Kurz = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


# ---------------------------------------------------------------- Öffentlich, nur mit Code

class Code(BaseModel):
    code: str = Field(max_length=40)


class Unterschrift(Code):
    methode: Literal["gezeichnet", "getippt"]
    bild: str = Field("", max_length=unterschrift.MAX_BILD * 4 // 3 + 4)
    name: str = Field("", max_length=100)  # nur bei „getippt"


def _versuch(request: Request) -> tuple:
    ip = request.client.host if request.client else "?"
    versuch = unterschrift.versuch_beginnen(ip)
    if versuch is None:
        raise HTTPException(429, "Zu viele Versuche. Bitte kurz warten.")
    return ip, versuch


def _vorgang(code: str, request: Request) -> dict:
    """Offener Vorgang zum Code. Alle Fehler sehen gleich aus."""
    ip, versuch = _versuch(request)
    v = db.unterschrift_vorgang(unterschrift.code_hash(code))
    if not v or not agent.mandate_path(v["mandate"]).exists():
        raise _ungueltig()
    unterschrift.versuch_gueltig(ip, versuch)
    return v


def _ungueltig() -> HTTPException:
    return HTTPException(404, "Der Code ist ungültig oder abgelaufen.")


@router.post("/api/unterschrift/oeffnen")
def oeffnen(c: Code, request: Request):
    v = _vorgang(c.code, request)
    return {"kanzlei": db.kanzlei().get("name", ""),
            **{k: v[k] for k in ("art", "titel", "text", "name")}}


@router.post("/api/unterschrift/absenden")
def absenden(u: Unterschrift, request: Request):
    v = _vorgang(u.code, request)
    bild = None
    if u.methode == "gezeichnet":
        # Auch mit richtigem Code: Ungültige Bilder kosten Rechenzeit und zählen als Versuch
        ip, versuch = _versuch(request)
        try:
            bild = unterschrift.bild_pruefen(u.bild)  # rechnet länger, deshalb ohne Sperre
        except unterschrift.UnterschriftFehler as e:
            raise HTTPException(400, str(e))
        unterschrift.versuch_gueltig(ip, versuch)
    elif not unterschrift.gleicher_name(u.name, v["name"]):
        raise HTTPException(400, "Der Name stimmt nicht mit der Angabe auf dieser Seite überein.")
    with analysen.fall_sperre:  # nicht gleichzeitig archivieren
        if not agent.mandate_path(v["mandate"]).exists() or not db.unterschrift_speichern(
                unterschrift.code_hash(u.code), u.methode, bild):
            raise _ungueltig()
    return {"ok": True}


@router.post("/api/unterschrift/beenden")
def beenden(c: Code, request: Request):
    """Ohne Unterschrift beenden. Vermerkt wird nur, dass der Vorgang beendet ist."""
    v = _vorgang(c.code, request)
    with analysen.fall_sperre:
        db.unterschrift_code_beenden(v["mandate"], "unterschrift",
                                     unterschrift.code_hash(c.code))
    return {"ok": True}


# ---------------------------------------------------------------- Im Fall

@router.get("/api/mandates/{slug}/unterschriften")
def liste(slug: str):
    fall_ordner(slug)
    return {"unterschriften": db.unterschriften(slug), "offen": db.unterschrift_offen(slug),
            "texte": [{k: t[k] for k in ("id", "art", "titel", "text")}
                      for t in db.unterschrift_texte() if t["freigegeben_am"]
                      and not t["deaktiviert_am"]]}


class Vorgang(BaseModel):
    text_id: int = Field(ge=1, lt=2**63)
    name: Kurz


@router.post("/api/mandates/{slug}/unterschriften/code")
def code_erzeugen(slug: str, v: Vorgang, request: Request):
    """Der Code wird nur hier einmal angezeigt. Ein offener älterer verfällt."""
    name, code = sauber(v)["name"], unterschrift.code_erzeugen()
    if not name:
        raise HTTPException(400, "Bitte den Namen der unterschreibenden Person angeben")
    bis = int(time.time()) + unterschrift.CODE_GILT_S
    with analysen.fall_sperre:
        fall_ordner(slug)
        if not db.unterschrift_code_neu(slug, unterschrift.code_hash(code), v.text_id, name,
                                        bis, nutzer(request)):
            raise HTTPException(409, "Dieser Text ist nicht mehr freigegeben")
    return {"code": code, "bis": bis}


@router.delete("/api/mandates/{slug}/unterschriften/code")
def code_abbrechen(slug: str, request: Request):
    with analysen.fall_sperre:
        fall_ordner(slug)
        if not db.unterschrift_code_beenden(slug, nutzer(request)):
            raise HTTPException(409, "Es gibt keinen offenen Code mehr")
    return {"ok": True}


def _widerruf_eintragen(slug: str, uid: int, request: Request) -> dict:
    """Gilt nur für die Zukunft. Der Eintrag bleibt als Nachweis erhalten."""
    u = db.unterschrift(uid, slug)
    if not u:
        raise HTTPException(404, "Eintrag nicht gefunden")
    if u["art"] == "kenntnis":
        raise HTTPException(409, "Eine Empfangsbestätigung lässt sich nicht widerrufen")
    if not db.unterschrift_widerrufen(uid, slug, nutzer(request)):
        raise HTTPException(409, "Der Widerruf ist schon eingetragen")
    return {"ok": True}


@router.post("/api/mandates/{slug}/unterschriften/{uid}/widerrufen")
def widerrufen(slug: str, uid: int, request: Request):
    with analysen.fall_sperre:
        fall_ordner(slug)
        return _widerruf_eintragen(slug, uid, request)


def _archivfall(name: str) -> str:
    """Name des archivierten Falls. Einträge hängen am Namen, er muss eindeutig sein."""
    eintraege = _archiv()
    if name not in eintraege:
        raise HTTPException(404, "Nicht im Archiv gefunden")
    slug = eintraege[name][0]
    if agent.mandate_path(slug).exists() or sum(s == slug for s, _ in eintraege.values()) > 1:
        raise HTTPException(409, "Es gibt mehrere Fälle mit diesem Namen")
    return slug


@router.get("/api/archiv/{name}/unterschriften")
def archiv_unterschriften(name: str, request: Request):
    """Im Archiv nur zum Widerrufen: ohne Text und Bild."""
    require_admin(request)
    return db.unterschriften(_archivfall(name))


@router.post("/api/archiv/{name}/unterschriften/{uid}/widerrufen")
def archiv_widerrufen(name: str, uid: int, request: Request):
    """Ohne Wiederherstellen: Das Archivdatum und damit der Richtwert bleiben."""
    require_admin(request)
    with analysen.fall_sperre:  # nicht gleichzeitig wiederherstellen
        return _widerruf_eintragen(_archivfall(name), uid, request)


@router.get("/api/mandates/{slug}/unterschriften/{uid}/ansicht")
def ansicht(slug: str, uid: int):
    """Genaue Fassung mit Bild, auch zum Drucken."""
    fall_ordner(slug)
    u = db.unterschrift(uid, slug)
    if not u:
        raise HTTPException(404, "Eintrag nicht gefunden")
    art = unterschrift.ARTEN[u["art"]]
    if u["methode"] == "gezeichnet":
        zeichen = ('<img alt="Gezeichnete Unterschrift" width="600" height="200" '
                   f'src="data:image/png;base64,{base64.b64encode(u["bild"]).decode()}">')
    else:
        zeichen = f"<p>Name eingetippt statt gezeichnet: <strong>{escape(u['name'])}</strong></p>"
    widerruf = (f"<p class='ueber'><strong>WIDERRUFEN</strong> am {escape(u['widerrufen_am'])}, "
                f"eingetragen von {escape(u['widerrufen_von'])}. Gilt nur für die Zukunft.</p>"
                if u["widerrufen_am"] else "")
    return HTMLResponse(f"""<!DOCTYPE html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{art} #{u['id']}</title><link rel="stylesheet" href="/static/blatt.css"></head><body>
<h1>{art}: {escape(u['titel'])}</h1>{widerruf}<pre>{escape(u['text'])}</pre>
<h2>Angaben zum Vorgang</h2>
<p>Name laut Kanzlei: {escape(u['name'])}<br>Zeitpunkt: {escape(u['unterschrieben_am'])}<br>
Text Nr. {u['text_id']} · Eintrag Nr. {u['id']} · Code erstellt von {escape(u['erstellt_von'])}</p>
{zeichen}
<p class="hinweis">Keine qualifizierte elektronische Signatur und kein Identitätsnachweis. Die Kanzlei
prüft die Identität selbst. Gibt Cloud-KI nicht frei.</p></body></html>""")


# ---------------------------------------------------------------- Texte (nur Admin)

class Text(BaseModel):
    art: Literal["kenntnis", "einwilligung", "schweigepflicht"]
    titel: Kurz
    text: str = Field(max_length=datenschutz.MAX_TEXT)


class Freigabe(BaseModel):
    geprueft: Literal[True]  # Admin bestätigt die rechtliche Prüfung


@router.get("/api/unterschrift-texte")
def texte(request: Request):
    require_admin(request)
    return {"texte": db.unterschrift_texte(), "vorlagen": unterschrift.vorlagen()}


@router.post("/api/unterschrift-texte")
def text_neu(t: Text, request: Request):
    """Jeder Text ist neu und danach unveränderlich."""
    require_admin(request)
    return {"id": db.unterschrift_text_neu(t.art, t.titel, t.text, nutzer(request))}


@router.post("/api/unterschrift-texte/{tid}/freigeben")
def text_freigeben(tid: int, f: Freigabe, request: Request):
    require_admin(request)
    t = next((t for t in db.unterschrift_texte() if t["id"] == tid), None)
    if not t:
        raise HTTPException(404, "Text nicht gefunden")
    if grund := datenschutz.hindernis(t["titel"]) or datenschutz.hindernis(t["text"]):
        raise HTTPException(400, grund)
    if not db.unterschrift_text_setzen(tid, "freigeben", nutzer(request)):
        raise HTTPException(409, "Dieser Text wurde schon einmal freigegeben. "
                                 "Bitte als neuen Text speichern.")
    return {"ok": True}


@router.post("/api/unterschrift-texte/{tid}/deaktivieren")
def text_deaktivieren(tid: int, request: Request):
    """Beendet auch offene Codes zu diesem Text. Unterschriften bleiben erhalten."""
    require_admin(request)
    if not db.unterschrift_text_setzen(tid, "deaktivieren", nutzer(request)):
        raise HTTPException(409, "Dieser Text ist nicht aktiv")
    return {"ok": True}
