"""Suche, Export, Protokoll und Sicherung."""
import re
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .. import agent, db
from .gemeinsam import nutzer, require_admin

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


@router.get("/api/export")
def export_api(request: Request):
    """Vollständiger Datenexport (offenes Format: JSON + Mandatsordner als ZIP-Pfad)."""
    require_admin(request)
    with db.conn() as c:
        daten = {}
        for t in ("settings", "users", "fristen", "kontakte", "zeiten",
                  "rechnungen", "vorlagen", "memory", "portal", "termine", "mandate_meta", "empfaenger", "analysen",
                  "ki_freigaben", "datenschutz_fassungen", "audit"):
            cols = [r[1] for r in c.execute(f"PRAGMA table_info({t})")]
            daten[t] = [dict(zip(cols, row)) for row in c.execute(f"SELECT * FROM {t}")]
    daten["settings"] = [s for s in daten["settings"] if s["key"] in EXPORT_EINSTELLUNGEN]
    for p in daten["portal"]:
        del p["token"]
    db.audit(nutzer(request), "datenexport")
    return {"export_datum": time.strftime("%Y-%m-%d %H:%M"),
            "mandatsverzeichnis": str(agent.MANDATE_DIR), "daten": daten}


@router.get("/api/audit")
def audit_api(request: Request, mandate: str = ""):
    require_admin(request)
    return db.audit_liste(mandate)


class Sicherung(BaseModel):
    passwort: str = Field("", max_length=200)


@router.post("/api/sicherung")
def sicherung_api(request: Request, s: Sicherung | None = None):
    require_admin(request)
    passwort = s.passwort if s else ""
    if passwort and (len(passwort) < 12 or not passwort.isprintable()):
        raise HTTPException(400, "Passwort: mindestens 12 druckbare Zeichen")
    from .. import sicherung
    try:
        r = sicherung.erstellen(agent.MANDATE_DIR, passwort)
    except (OSError, RuntimeError) as e:
        raise HTTPException(500, f"Sicherung fehlgeschlagen: {e}")
    db.audit(nutzer(request), "sicherung", "", r["datei"])
    return r
