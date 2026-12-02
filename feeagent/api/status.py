"""Statusseite (nur Admin): Zahlen und Zeiten, nie Namen von Fällen oder Dateien."""
import os
import shutil
import time

from fastapi import APIRouter, Request

from .. import agent, autosicherung, db, freigabe, gesamtsicherung, kosit, paperless, xrechnung
from .gemeinsam import require_admin

router = APIRouter()


@router.get("/api/status")
def status(request: Request):
    """Nur lesen, ohne Sperren und ohne das Sicherungsziel. Paperless hat eine kurze Frist."""
    require_admin(request)
    auto, kopien = autosicherung.status(), paperless.status()
    gesamt, stoerung, ki_lokal = gesamtsicherung.letzte(), paperless.erreichbar(), agent.lokale_ki()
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
        "gesamtsicherung": gesamt,
        "kosit": kosit.versionen() if kosit.verfuegbar() else None,
        "ki_lokal": ki_lokal,
        "paperless": {
            "stoerung": stoerung, "aktiv": kopien["aktiv"],
            "angehalten": kopien["angehalten"], "zahlen": kopien["zahlen"],
            "loeschungen_offen": kopien["loeschungen_offen"]},
        "offen": offene_schritte(auto["aktiv"], gesamt, ki_lokal, stoerung, kopien["aktiv"])}


def offene_schritte(auto_aktiv: bool, gesamt: dict, ki_lokal, stoerung: str,
                    uebergabe: bool) -> list:
    """„Was fehlt noch?“: offene Einrichtungsschritte. wo = Seite (#/…) oder Stelle der Doku."""
    offen = []
    if any(k["role"] == "admin" and k["passwort"] != "eigen" for k in db.load_users().values()):
        offen.append(("Ein Admin-Konto hat noch das Startpasswort oder kein Passwort. Bitte "
                      "anmelden und ein eigenes Passwort setzen.", "#/verwaltung"))
    kanzlei = db.kanzlei()
    if any(f.startswith("Kanzlei") for f in xrechnung.fehler(kanzlei, {})):
        offen.append(("Die Kanzleidaten für Rechnungen sind unvollständig. Bitte in der Verwaltung "
                      "unter „Kanzlei und Rechnungen“ ergänzen.", "#/verwaltung"))
    if not kanzlei.get("bundesland"):
        offen.append(("Das Bundesland fehlt. Ohne es kennt FEE-Agent die Feiertage für § 193 BGB "
                      "nicht. Bitte unter „Kanzlei und Rechnungen“ wählen.", "#/verwaltung"))
    if not auto_aktiv:
        offen.append(("Die automatische verschlüsselte Sicherung ist nicht eingeschaltet.",
                      "docs/SICHERUNG.md, Abschnitt 4 „In FEE-Agent einrichten“"))
    # Gesamtsicherung und Offline-Kopie gibt es nur in der Docker-Installation
    if os.environ.get("FEE_GESAMTSICHERUNG"):
        if not gesamt["zeit"]:
            offen.append(("Es ist noch keine Gesamtsicherung gelungen (docker/sichern.sh).",
                          "docs/SICHERUNG.md, Abschnitt 11 „Gesamtsicherung mit Docker“"))
        if not gesamt["offline"]:
            offen.append(("Es gibt noch keine Offline-Kopie (docker/offline-kopie.sh).",
                          "docs/SICHERUNG.md, Abschnitt 6 „Zusätzlich eine Offline-Kopie“"))
    gespeichert = "endpoint" in db.get_settings({}) or ki_lokal
    if not gespeichert or all(map(freigabe.fehler, db.ki_ziele().values())):
        offen.append(("Die KI ist nicht eingerichtet. Bitte das Modell in der Verwaltung unter "
                      "„KI-Modelle und Stundensatz“ eintragen und speichern.",
                      "docs/INSTALLATION.md, Abschnitt „KI auf einem eigenen Rechner oder in der Cloud“"))
    if not stoerung and not uebergabe:
        offen.append(("Paperless läuft, aber die Übergabe neuer Dokumente ist ausgeschaltet.",
                      "#/verwaltung"))
    return [{"text": t, "wo": w} for t, w in offen]
