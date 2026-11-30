"""KI-Analysen im Hintergrund, mit gespeichertem Fortschritt.

shortcut: eine Analyse zur Zeit im selben Prozess. Für parallele Analysen oder
mehrere Serverprozesse wäre eine eigene Warteschlange nötig.
"""
import threading
from pathlib import Path

from . import agent, db

_nacheinander = threading.Lock()  # schont lokale Modelle


def kontext(ordner: Path) -> str:
    """Akte und die drei neuesten Dokumente dieses Falls."""
    md = ordner / "MANDAT.md"
    ctx = md.read_text(encoding="utf-8")[:8000] if md.exists() else ""
    dok = ordner / "dokumente"
    texte = sorted([*dok.glob("*.txt"), *dok.glob("*.csv")],
                   key=lambda d: d.stat().st_mtime, reverse=True)
    for t in texte[:3]:
        ctx += (f"\n\n--- Dokument {t.stem} ---\n"
                + t.read_text(encoding="utf-8", errors="replace")[:6000])
    return ctx


def starten(ordner: Path, frage: str, cfg: dict, nutzer: str) -> int | None:
    """Analyse im Hintergrund starten; None, wenn im Fall schon eine läuft."""
    aid = db.analyse_neu(ordner.name, nutzer, frage, cfg["model"])
    if aid is not None:
        threading.Thread(target=_lauf, args=(aid, ordner, frage, cfg), daemon=True).start()
    return aid


def _lauf(aid: int, ordner: Path, frage: str, cfg: dict) -> None:
    with _nacheinander:
        if not db.analyse_setzen(aid, status="laeuft"):
            return  # schon vor dem Start abgebrochen
        try:
            r = agent.run_workflow(
                frage, kontext(ordner), cfg, mandate_dir=ordner,
                fortschritt=lambda phasen: db.analyse_setzen(aid, phasen=phasen))
            if r.get("abgebrochen"):
                return
            if r.get("fehler"):
                db.analyse_setzen(aid, status="fehler", fehler=r["fehler"])
            else:
                db.analyse_setzen(aid, status="fertig", ergebnis=r["final"])
        except Exception as e:  # noqa: BLE001 – sonst hinge die Analyse ewig auf "läuft"
            db.analyse_setzen(aid, status="fehler", fehler=f"Unerwarteter Fehler: {e}")
