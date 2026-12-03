"""Zeiten, Rechnungen und RVG."""
import hashlib
import re
import time
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from html import escape
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from .. import db, kosit
from .. import rvg as fee_rvg
from .gemeinsam import (
    ID,
    datum_ok,
    fall_ordner,
    load_config,
    nutzer,
    require_admin,
    sauber,
    stundensatz_lesen,
)

router = APIRouter()


class Zeit(BaseModel):
    datum: str   # JJJJ-MM-TT
    minuten: int
    text: str


@router.get("/api/mandates/{slug}/zeiten")
def zeiten_liste(slug: str):
    fall_ordner(slug)
    return {"eintraege": db.zeiten(slug), "summe": db.zeiten_summe(slug)}


@router.post("/api/mandates/{slug}/zeiten")
def zeit_neu(slug: str, z: Zeit):
    fall_ordner(slug)
    if not datum_ok(z.datum) or not z.text.strip() \
            or not (1 <= z.minuten <= 24 * 60):
        raise HTTPException(400, "Datum (JJJJ-MM-TT), Minuten (1-1440) und Text erforderlich")
    return db.zeit_add(slug, z.datum, z.minuten, z.text.strip()[:500])


@router.delete("/api/mandates/{slug}/zeiten/{zid}")
def zeit_weg(slug: str, zid: ID, request: Request):
    require_admin(request)
    fall_ordner(slug)
    db.zeit_del(zid, slug)
    return {"ok": True}


@router.post("/api/mandates/{slug}/zeiten/abrechnen")
def zeiten_abrechnen(slug: str, request: Request):
    """Alle offenen Zeiten als abgerechnet markieren (Rechnungsvorbereitung)."""
    require_admin(request)
    fall_ordner(slug)
    n = db.zeiten_abrechnen(slug)
    db.audit(nutzer(request), "zeiten-abrechnen", slug, str(n))
    return {"ok": True, "abgerechnet": n, "summe": db.zeiten_summe(slug)}


@router.get("/api/mandates/{slug}/rechnungen")
def rechnungen_liste(slug: str):
    fall_ordner(slug)
    return db.rechnungen(slug)


class Empfaenger(BaseModel):
    name: str = Field("", max_length=200)
    strasse: str = Field("", max_length=200)
    plz: str = Field("", max_length=10)
    ort: str = Field("", max_length=100)
    email: str = Field("", max_length=200)
    referenz: str = Field("", max_length=100)  # z. B. Leitweg-ID


@router.get("/api/mandates/{slug}/empfaenger")
def empfaenger_lesen(slug: str):
    fall_ordner(slug)
    return Empfaenger(**db.empfaenger(slug))


@router.put("/api/mandates/{slug}/empfaenger")
def empfaenger_speichern(slug: str, e: Empfaenger, request: Request):
    require_admin(request)
    fall_ordner(slug)
    db.empfaenger_set(slug, sauber(e))
    db.audit(nutzer(request), "rechnungsempfaenger", slug)
    return {"ok": True}


class Posten(BaseModel):
    """Weitere Position. Bei RVG berechnet der Server den Betrag, nie der Client."""
    art: Literal["auslage", "rvg", "vorschuss"]
    text: str = Field(..., max_length=300)
    betrag: float | str = ""  # netto, Auslage und Vorschuss
    vv: str = Field("", max_length=10)  # RVG: Nummer im Vergütungsverzeichnis
    satz: float | str = ""
    wert: float | str = ""     # Gegenstandswert


class RechnungNeu(BaseModel):
    stundensatz: float | str = ""  # leer = Wert aus den Einstellungen
    art: Literal["rechnung", "vorschuss"] = "rechnung"
    zeiten: bool = True            # freigegebene Zeiten übernehmen
    positionen: list[Posten] = Field([], max_length=50)
    pauschale: bool = False        # Nr. 7002 VV RVG
    # anzurechnende Vorschussrechnungen
    vorschuesse: list[Annotated[int, Field(ge=1, le=2**63 - 1)]] = Field([], max_length=20)


def _zahl(wert, was: str, hoechstens: float) -> Decimal:
    """Zahl aus Eingabe ("1.234,50", "1234.5", 12): über 0 und höchstens `hoechstens`."""
    t = str(wert).strip()
    # Tausenderpunkte nur in Texteingaben: JSON-Zahl 1.234 bleibt 1,234
    if isinstance(wert, str) and re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d+)?", t):
        t = t.replace(".", "")
    try:
        z = Decimal(t.replace(",", "."))
    except InvalidOperation:
        z = Decimal(-1)
    if not (z.is_finite() and 0 < z <= hoechstens):
        raise HTTPException(400, f"{was} ungültig")
    return z


def _posten(p: Posten, art: str) -> dict:
    text = sauber(p)["text"]
    if not text:
        raise HTTPException(400, "Jede Position braucht eine Bezeichnung")
    if p.art == "rvg":
        if not re.fullmatch(r"[0-9]{4}", p.vv):
            raise HTTPException(400, f"{text}: VV-Nummer ungültig (vier Ziffern, z. B. 3100)")
        wert = _zahl(p.wert, f"{text}: Gegenstandswert", fee_rvg.MAX_WERT)
        satz = _zahl(p.satz, f"{text}: Gebührensatz", 10)
        g = fee_rvg.gebuehr(float(wert), float(satz))
        return {"art": "rvg", "vv": p.vv, "text": text, "satz": float(satz),
                "wert": float(wert), "betrag": g["betrag"]}
    if p.art == "vorschuss" and art != "vorschuss":
        raise HTTPException(400, "Vorschussbeträge nur in einer Vorschussrechnung")
    betrag = _zahl(p.betrag, f"{text}: Betrag", 1_000_000).quantize(Decimal("0.01"), ROUND_HALF_UP)
    if not betrag:
        raise HTTPException(400, f"{text}: Betrag ungültig")
    return {"art": p.art, "text": text, "betrag": float(betrag)}


@router.post("/api/mandates/{slug}/rechnungen")
def rechnung_neu(slug: str, request: Request, neu: RechnungNeu | None = None):
    """Rechnung oder Vorschussrechnung aus freigegebenen Zeiten und weiteren Positionen."""
    require_admin(request)
    fall_ordner(slug)
    neu = neu or RechnungNeu()
    if neu.art == "vorschuss" and (neu.vorschuesse or neu.zeiten):
        raise HTTPException(400, "Eine Vorschussrechnung enthält keine Zeiten und rechnet "
                                 "keine Vorschüsse an")
    stundensatz = stundensatz_lesen(neu.stundensatz or load_config().get("stundensatz")) \
        if neu.zeiten else 0
    extra = [_posten(p, neu.art) for p in neu.positionen]
    from .. import xrechnung
    kanzlei, empfaenger = db.kanzlei(), db.empfaenger(slug)
    if fehlt := xrechnung.fehler(kanzlei, empfaenger):
        raise HTTPException(400, "Rechnung nicht möglich. " + "; ".join(fehlt))
    try:
        r = db.rechnung_erstellen(slug, stundensatz, kanzlei, empfaenger, neu.art, neu.zeiten,
                                  extra, neu.pauschale, neu.vorschuesse)
    except ValueError as f:
        raise HTTPException(400, str(f)) from None
    if not r:
        raise HTTPException(400, "Keine Positionen: keine offenen (freigegebenen) Zeiten und "
                                 "keine weiteren Positionen")
    db.audit(nutzer(request), "rechnung-erstellen", slug,
             f"{r['nummer']} ({r['art']})" + "".join(
                 f", rechnet {v['nummer']} an" for v in r["daten"].get("vorschuesse", [])))
    return _mit_kosit(r)


def _mit_kosit(r: dict) -> dict:
    """Erst nach dem Speichern: Auch eine abgelehnte Rechnung ist erstellt und hat ihre Nummer."""
    from .. import xrechnung
    if r["daten"]["empfaenger"].get("email"):
        r["kosit"] = _kosit(r, xrechnung.xml(r).encode())
    return r


@router.post("/api/mandates/{slug}/rechnungen/{rid}/storno")
def rechnung_storno(slug: str, rid: ID, request: Request):
    """Stornorechnung (Typ 381) erzeugen. Das Original bleibt, seine Zeiten werden frei."""
    require_admin(request)
    fall_ordner(slug)
    try:
        s = db.rechnung_stornieren(rid, slug)
    except LookupError as f:
        raise HTTPException(404, str(f)) from None
    except ValueError as f:
        raise HTTPException(400, str(f)) from None
    original = db.rechnung(rid, slug)
    db.audit(nutzer(request), "rechnung-storno", slug, f"{s['nummer']} storniert {original['nummer']}")
    s = _mit_kosit(s)
    if original["zahlstatus"] == "bezahlt":
        s["warnung"] = (f"Rechnung {original['nummer']} war bezahlt: "
                        "Rückzahlung selbst veranlassen")
    return s


def _kosit(r: dict, xml: bytes) -> dict:
    """Gespeichertes Ergebnis, wenn es genau zu dieser Datei gehört, sonst neu prüfen.

    Nur das erste endgültige Ergebnis wird gespeichert, ein späteres steht nur in der Antwort.
    """
    if r["kosit"] and r["kosit"]["sha256"] == hashlib.sha256(xml).hexdigest():
        return r["kosit"]
    ergebnis = kosit.pruefen(xml)
    if ergebnis["status"] in ("akzeptiert", "abgelehnt"):
        db.rechnung_kosit(r["id"], ergebnis)
    return ergebnis


@router.get("/api/mandates/{slug}/rechnungen/{rid}")
def rechnung_detail(slug: str, rid: ID):
    fall_ordner(slug)
    r = db.rechnung(rid, slug)
    if not r:
        raise HTTPException(404, "Rechnung nicht gefunden")
    return r


@router.get("/api/mandates/{slug}/rechnungen/{rid}/druck")
def rechnung_druck(slug: str, rid: ID):
    """Druckoptimierte Rechnung (Browser-Druck → PDF speichern)."""
    fall_ordner(slug)
    r = db.rechnung(rid, slug)
    if not r:
        raise HTTPException(404, "Rechnung nicht gefunden")
    d = r["daten"]
    if not d:
        raise HTTPException(409, "Alte Rechnung ohne Pflichtangaben: bitte neu klären")
    from .. import xrechnung
    k, e = d["kanzlei"], d["empfaenger"]
    art = d.get("art", "rechnung")
    euro = xrechnung.euro
    vz = -1 if art == "storno" else 1  # Storno: gleiche Beträge, als Gutschrift negativ

    def de(tag):
        return date.fromisoformat(tag).strftime("%d.%m.%Y")

    def zeile(p):
        if p.get("art", "zeit") == "zeit":
            return (f"<tr><td>{de(p['datum'])}</td><td>{escape(p['text'])}</td>"
                    f"<td class='r'>{p['minuten']} Min.</td><td class='r'>{euro(vz * p['betrag'])}</td></tr>")
        angaben = xrechnung.rvg_angaben(p)
        return (f"<tr><td></td><td>{escape(xrechnung.bezeichnung(p))}"
                + (f"<br><span class='klein'>{escape(angaben)}</span>" if angaben else "")
                + f"</td><td class='r'>1</td><td class='r'>{euro(vz * p['betrag'])}</td></tr>")

    pos = "".join(zeile(p) for p in d["positionen"])
    steuer = (f"<tr><td colspan='3'>zzgl. 19 % Umsatzsteuer</td><td class='r'>{euro(vz * d['ust'])}</td></tr>"
              if k["steuer"] == "19" else
              f"<tr><td colspan='4'>{escape(xrechnung.KLEIN)}</td></tr>")
    vorab = "".join(
        f"<tr><td colspan='3'>abzüglich bezahlte Vorschussrechnung {escape(v['nummer'])} vom "
        f"{de(v['datum'])} (netto {euro(v['netto'])}, darin USt {euro(v['ust'])})</td>"
        f"<td class='r'>{euro(-vz * v['brutto'])}</td></tr>" for v in d.get("vorschuesse", []))
    if vorab:
        vorab += (f"<tr class='summe'><td colspan='3'>Noch zu zahlen</td>"
                  f"<td class='r'>{euro(vz * d['zahlbetrag'])}</td></tr>")
        hinweis = ("<p class='klein'>Die Umsatzsteuer ist für die gesamte Leistung ausgewiesen. "
                   "Die Vorschüsse sind mit ihrem Bruttobetrag abgezogen, die darin enthaltene "
                   "Umsatzsteuer ist je Vorschuss genannt.</p>")
    else:
        hinweis = ""
    if d["von"]:
        zeitraum = f"Leistungszeitraum: {de(d['von'])} bis {de(d['bis'])}"
    elif art == "vorschuss":
        zeitraum = "Vorschuss nach § 9 RVG auf die noch zu erbringende Tätigkeit"
    else:
        zeitraum = "Leistungsdatum: entspricht dem Rechnungsdatum"
    if any(p.get("art", "zeit") == "zeit" for p in d["positionen"]):
        zeitraum += f"<br>Stundensatz (netto): {euro(r['stundensatz'])}"
    if art == "storno":
        b = d["storno"]
        kopf = (f"<p><strong>Storno der Rechnung {escape(b['nummer'])} vom {de(b['datum'])}.</strong> "
                "Diese Stornorechnung hebt die Rechnung mit allen Positionen und Beträgen auf.</p>")
        zahlung = "<p>Bereits gezahlte Beträge werden erstattet oder verrechnet.</p>"
    else:
        kopf = ""
        zahlbetrag = d.get("zahlbetrag", d["brutto"])
        zahlung = (f"<p>Zahlbar bis {de(d['faellig'])} auf IBAN {escape(k['iban'])}, "
                   f"Verwendungszweck {escape(r['nummer'])}.</p>" if zahlbetrag > 0
                   else "<p>Der Rechnungsbetrag ist durch die Vorschüsse beglichen.</p>")
    titel = escape(f"{xrechnung.TITEL[art]} {r['nummer']}")
    nummern = " · ".join(f"{t}: {escape(k[f])}" for f, t in
                         (("steuernummer", "Steuernummer"), ("ust_id", "USt-IdNr.")) if k.get(f))
    html = f"""<!DOCTYPE html><html lang="de"><head><meta charset="utf-8">
<title>{titel}</title>
<link rel="stylesheet" href="/static/blatt.css"></head>
<script src="/static/drucken.js" defer></script><body>
<p class="klein">{escape(k['name'])} · {escape(k['strasse'])} · {escape(k['plz'])} {escape(k['ort'])}</p>
<p>{escape(e['name'])}<br>{escape(e['strasse'])}<br>{escape(e['plz'])} {escape(e['ort'])}</p>
<h1>{titel}</h1>{kopf}
<p>Rechnungsdatum: {de(r['datum'])}<br>{zeitraum}</p>
<table><tr><th>Datum</th><th>Leistung</th><th class="r">Menge</th><th class="r">Betrag</th></tr>{pos}
<tr><td colspan="3">Nettobetrag</td><td class="r">{euro(vz * d['netto'])}</td></tr>{steuer}
<tr class="summe"><td colspan="3">Rechnungsbetrag</td><td class="r">{euro(vz * d['brutto'])}</td></tr>{vorab}</table>
{hinweis}{zahlung}
<p class="klein">{escape(k['ansprechpartner'])} · {escape(k['telefon'])} · {escape(k['email'])}<br>{nummern}</p>
</body></html>"""
    return HTMLResponse(html)


class RvgRequest(BaseModel):
    streitwert: float
    satz: float
    ust: bool = False


@router.post("/api/rvg")
def rvg_rechnen(r: RvgRequest):
    """Gebührenrechner nach § 13 RVG (Stand 2025)."""
    from .. import rvg as fee_rvg
    g = fee_rvg.gebuehr(r.streitwert, r.satz)
    if not g:
        raise HTTPException(400, "Streitwert muss über 0 und höchstens 30.000.000 € "
                                 "sein (§ 22 Abs. 2 RVG), Satz über 0 und höchstens 10")
    if not r.ust:
        del g["betrag_inkl_ust"]
    return g


@router.post("/api/mandates/{slug}/rechnungen/{rid}/zahlung")
def zahlung_api(slug: str, rid: ID, request: Request, status: str = "bezahlt", gezahlt_am: str = ""):
    require_admin(request)
    fall_ordner(slug)
    if status not in ("offen", "bezahlt", "mahnung") or \
            (gezahlt_am and not datum_ok(gezahlt_am)):
        raise HTTPException(400, "Status (offen|bezahlt|mahnung) oder Datum ungültig")
    r = db.rechnung(rid, slug)
    if not r:
        raise HTTPException(404, "Rechnung nicht gefunden")
    if r["angerechnet_in"] and status != "bezahlt":
        raise HTTPException(409, f"Vorschuss ist in {r['angerechnet_in']} angerechnet: "
                                 "erst diese Rechnung stornieren")
    db.rechnung_zahlstatus(rid, slug, status, (gezahlt_am or time.strftime("%Y-%m-%d"))
                           if status == "bezahlt" else "")
    db.audit(nutzer(request), f"zahlung-{status}", slug, f"R{rid}")
    return db.rechnung(rid, slug)


@router.get("/api/mandates/{slug}/rechnungen/{rid}/xrechnung")
def xrechnung_api(slug: str, rid: ID):
    """Rechnung im Format XRechnung 3.0 (CII). Der Dateiname nennt das KoSIT-Ergebnis."""
    from .. import xrechnung
    fall_ordner(slug)
    r = db.rechnung(rid, slug)
    if not r:
        raise HTTPException(404, "Rechnung nicht gefunden")
    if not r["daten"]:
        raise HTTPException(409, "Alte Rechnung ohne Pflichtangaben: keine E-Rechnung möglich")
    if not r["daten"]["empfaenger"].get("email"):
        raise HTTPException(409, "Für die E-Rechnung fehlte beim Erstellen die E-Mail "
                                 "des Empfängers")
    xml = xrechnung.xml(r).encode()
    endung = {"akzeptiert": "", "abgelehnt": "-abgelehnt"}.get(_kosit(r, xml)["status"], "-ungeprueft")
    return Response(xml, media_type="application/xml",
                    headers={"Content-Disposition":
                             f'attachment; filename="{r["nummer"]}-xrechnung{endung}.xml"'})
