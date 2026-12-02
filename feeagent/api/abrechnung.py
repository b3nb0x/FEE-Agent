"""Zeiten, Rechnungen und RVG."""
import hashlib
import time
from datetime import date
from html import escape

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from .. import db, kosit
from .gemeinsam import (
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
def zeit_weg(slug: str, zid: int, request: Request):
    require_admin(request)
    db.zeit_del(zid, slug)
    return {"ok": True}


@router.post("/api/mandates/{slug}/zeiten/abrechnen")
def zeiten_abrechnen(slug: str, request: Request):
    """Alle offenen Zeiten als abgerechnet markieren (Rechnungsvorbereitung)."""
    require_admin(request)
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


class RechnungNeu(BaseModel):
    stundensatz: float | str = ""  # leer = Wert aus den Einstellungen


@router.post("/api/mandates/{slug}/rechnungen")
def rechnung_neu(slug: str, request: Request, neu: RechnungNeu | None = None):
    """Rechnung aus abgerechneten, noch nicht fakturierten Zeiten erstellen."""
    require_admin(request)
    fall_ordner(slug)
    stundensatz = stundensatz_lesen((neu and neu.stundensatz)
                               or load_config().get("stundensatz"))
    if stundensatz <= 0:
        raise HTTPException(400, "Erst einen Stundensatz eingeben oder in den "
                                 "Einstellungen festlegen")
    from .. import xrechnung
    kanzlei, empfaenger = db.kanzlei(), db.empfaenger(slug)
    if fehlt := xrechnung.fehler(kanzlei, empfaenger):
        raise HTTPException(400, "Rechnung nicht möglich. " + "; ".join(fehlt))
    r = db.rechnung_erstellen(slug, stundensatz, kanzlei, empfaenger)
    if not r:
        raise HTTPException(400, "Keine offenen (abgerechneten) Zeiten vorhanden")
    db.audit(nutzer(request), "rechnung-erstellen", slug, r["nummer"])
    # Erst nach dem Speichern: Auch eine abgelehnte Rechnung ist erstellt und hat ihre Nummer
    if empfaenger.get("email"):
        r["kosit"] = _kosit(r, xrechnung.xml(r).encode())
    return r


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
def rechnung_detail(slug: str, rid: int):
    r = db.rechnung(rid, slug)
    if not r:
        raise HTTPException(404, "Rechnung nicht gefunden")
    return r


@router.get("/api/mandates/{slug}/rechnungen/{rid}/druck")
def rechnung_druck(slug: str, rid: str):
    """Druckoptimierte Rechnung (Browser-Druck → PDF speichern)."""
    r = db.rechnung(int(rid), slug)
    if not r:
        raise HTTPException(404, "Rechnung nicht gefunden")
    d = r["daten"]
    if not d:
        raise HTTPException(409, "Alte Rechnung ohne Pflichtangaben: bitte neu klären")
    from .. import xrechnung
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
<link rel="stylesheet" href="/static/blatt.css"></head>
<script src="/static/drucken.js" defer></script><body>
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
def zahlung_api(slug: str, rid: int, request: Request, status: str = "bezahlt", gezahlt_am: str = ""):
    require_admin(request)
    if status not in ("offen", "bezahlt", "mahnung") or \
            (gezahlt_am and not datum_ok(gezahlt_am)):
        raise HTTPException(400, "Status (offen|bezahlt|mahnung) oder Datum ungültig")
    if not db.rechnung(rid, slug):
        raise HTTPException(404, "Rechnung nicht gefunden")
    db.rechnung_zahlstatus(rid, slug, status, (gezahlt_am or time.strftime("%Y-%m-%d"))
                           if status == "bezahlt" else "")
    db.audit(nutzer(request), f"zahlung-{status}", slug, f"R{rid}")
    return db.rechnung(rid, slug)


@router.get("/api/mandates/{slug}/rechnungen/{rid}/xrechnung")
def xrechnung_api(slug: str, rid: int):
    """Rechnung im Format XRechnung 3.0 (CII). Der Dateiname nennt das KoSIT-Ergebnis."""
    from .. import xrechnung
    r = db.rechnung(int(rid), slug)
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
