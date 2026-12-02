"""Suche, Export und Protokoll."""
import base64
import re
import time

from fastapi import APIRouter, Request

from .. import agent, db, paperless
from .gemeinsam import nutzer, originale, require_admin, volltext_datei

router = APIRouter()

# Nur diese Einstellungen stehen im Export, also keine Zugangsdaten
EXPORT_EINSTELLUNGEN = ("endpoint", "model", "cloud_endpoint", "cloud_model",
                       "stundensatz", "kanzlei")


@router.get("/api/suche")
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


@router.get("/api/suche/paperless")
def suche_paperless(q: str = ""):
    """Ergänzt /api/suche. Eigene Abfrage, damit die eigenen Treffer nie auf Paperless warten."""
    if len(q) < 3:
        return {"treffer": [], "hinweis": ""}
    r = paperless.suche(q)
    rx = re.compile(re.escape(q), re.I)
    aktiv = [m["slug"] for m in agent.list_mandates()]  # ohne Archiv
    treffer = []
    for u, kontext in r["treffer"]:
        if u["mandate"] not in aktiv:
            continue  # archiviert oder eine Rechnung an die Kanzlei
        ordner = agent.mandate_path(u["mandate"])
        original = originale(ordner).get(u["datei"])
        if not original:
            continue
        eigener = volltext_datei(ordner, original)
        if eigener and rx.search(eigener.read_text(encoding="utf-8", errors="replace")):
            continue  # steht schon in den eigenen Treffern
        treffer.append({"mandate": u["mandate"], "datei": f"{u['datei']} (Paperless)",
                        "kontext": kontext})
    return {"treffer": treffer, "hinweis": r["hinweis"]}


@router.get("/api/export")
def export_api(request: Request):
    """Vollständiger Datenexport (offenes Format: JSON + Mandatsordner als ZIP-Pfad)."""
    require_admin(request)
    with db.conn() as c:
        daten = {}
        for t in ("settings", "users", "fristen", "kontakte", "zeiten",
                  "rechnungen", "vorlagen", "memory", "portal", "termine", "mandate_meta", "empfaenger", "analysen",
                  "ki_freigaben", "unterschrift_texte", "unterschriften",
                  "datenschutz_fassungen", "uebergaben", "paperless_loeschungen",
                  "ordner", "datei_ordner",
                  "audit"):
            cols = [r[1] for r in c.execute(f"PRAGMA table_info({t})")]
            daten[t] = [dict(zip(cols, row)) for row in c.execute(f"SELECT * FROM {t}")]
    daten["settings"] = [s for s in daten["settings"] if s["key"] in EXPORT_EINSTELLUNGEN]
    for p in daten["portal"]:
        del p["token"]
    for u in daten["unterschriften"]:  # ohne das Bild wäre der Nachweis unvollständig
        u["bild"] = base64.b64encode(u["bild"]).decode() if u["bild"] else None
    db.audit(nutzer(request), "datenexport")
    return {"export_datum": time.strftime("%Y-%m-%d %H:%M"),
            "mandatsverzeichnis": str(agent.MANDATE_DIR), "daten": daten}


@router.get("/api/audit")
def audit_api(request: Request, mandate: str = ""):
    require_admin(request)
    return db.audit_liste(mandate)
