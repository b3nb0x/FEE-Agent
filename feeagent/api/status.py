"""Statusseite (nur Admin): Zahlen und Zeiten, nie Namen von Fällen oder Dateien."""
import shutil
import time

from fastapi import APIRouter, Request

from .. import agent, autosicherung, db, gesamtsicherung, kosit, paperless
from .gemeinsam import require_admin

router = APIRouter()


@router.get("/api/status")
def status(request: Request):
    """Nur lesen, ohne Sperren und ohne das Sicherungsziel. Paperless hat eine kurze Frist."""
    require_admin(request)
    auto, kopien = autosicherung.status(), paperless.status()
    # Daten und Fälle können auf verschiedenen Datenträgern liegen
    orte = {p.stat().st_dev: shutil.disk_usage(p)
            for p in (db.DB_PATH.parent, agent.MANDATE_DIR) if p.exists()}
    return {
        "zeit": int(time.time()), "version": request.app.version, "datenbank": db.lesbar(),
        "speicher": [{"frei": o.free, "gesamt": o.total} for o in orte.values()],
        "sicherung": {
            "aktiv": auto["aktiv"], "erfolg": auto["letzter_erfolg"],
            "letzte": next(({k: r[k] for k in ("beendet", "status", "fehler")}
                            for r in auto["laeufe"] if r["status"] != "laeuft"), None),
            "von_hand": db.audit_zuletzt("sicherung")},
        "gesamtsicherung": gesamtsicherung.letzte(),
        "kosit": kosit.versionen() if kosit.verfuegbar() else None,
        "ki_lokal": agent.lokale_ki(),
        "paperless": {
            "stoerung": paperless.erreichbar(), "aktiv": kopien["aktiv"],
            "angehalten": kopien["angehalten"], "zahlen": kopien["zahlen"],
            "loeschungen_offen": kopien["loeschungen_offen"]}}
