"""Mandantenportal (ohne Anmeldung, nur mit Link)."""
import re
from datetime import date
from html import escape

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from .. import agent, db
from .gemeinsam import fall_ordner, nutzer, require_admin

router = APIRouter()


@router.post("/api/mandates/{slug}/portal")
def portal_link(request: Request, slug: str):
    """Portal-Link für ein Mandat erzeugen (Admin)."""
    require_admin(request)
    fall_ordner(slug)
    token, bis = db.portal_token(slug)
    gueltig_bis = date.fromtimestamp(bis).isoformat()
    db.audit(nutzer(request), "portal-link", slug, f"gültig bis {gueltig_bis}")
    return {"ok": True, "url": f"/portal/{token}", "gueltig_bis": gueltig_bis}


@router.delete("/api/mandates/{slug}/portal")
def portal_sperren(slug: str, request: Request):
    require_admin(request)
    db.portal_widerrufen(slug)
    db.audit(nutzer(request), "portal-widerrufen", slug)
    return {"ok": True}


@router.get("/portal/{token}")
def portal(token: str):
    """Read-only Statusseite für den Mandanten (ohne Login)."""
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
        f"<tr class='{'ueber' if f['ueberfaellig'] else ''}'><td>{date.fromisoformat(f['datum']):%d.%m.%Y}</td>"
        f"<td>{'⚠️ ' if f['ueberfaellig'] else ''}{escape(f['text'])}</td></tr>"
        for f in offen) or "<tr><td colspan=2>Keine offenen Fristen</td></tr>"
    html = f"""<!DOCTYPE html><html lang="de"><head><meta charset="utf-8">
<title>Mandat {escape(slug)}</title>
<link rel="stylesheet" href="/static/blatt.css"></head>
<body>
<h1>Mandat: {escape(slug)}</h1>
<h2>Sachverhalt</h2><pre>{escape(sachverhalt)}</pre>
<h2>Offene Fristen</h2><table>{fr_rows}</table>
<p class="hinweis">Die Fristenliste ist möglicherweise nicht vollständig. Diese Seite zeigt einen Auszug Ihres Mandats und ist keine
Rechtsberatung im Sinne des RDG. Bei Fristen: bitte umgehend Kontakt aufnehmen.</p>
</body></html>"""
    return HTMLResponse(html)
