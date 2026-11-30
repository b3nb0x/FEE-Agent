"""KI-Analysen im Hintergrund, mit gespeichertem Fortschritt.

shortcut: eine Analyse zur Zeit im selben Prozess. Für parallele Analysen oder
mehrere Serverprozesse wäre eine eigene Warteschlange nötig.
"""
import threading
from pathlib import Path

from . import agent, db
from . import memory as fee_memory

_nacheinander = threading.Lock()  # schont lokale Modelle

# Verhindert Archivieren, während eine Analyse startet oder Falldaten schreibt.
# Nur kurz halten, nie während eines Modellaufrufs. Reihenfolge: erst _nacheinander.
fall_sperre = threading.Lock()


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
    """Analyse im Hintergrund starten; None, wenn im Fall schon eine läuft.

    Der Aufrufer hält fall_sperre und hat darunter geprüft, dass der Ordner existiert.
    """
    aid = db.analyse_neu(ordner.name, nutzer, frage, cfg["model"])
    if aid is not None:
        threading.Thread(target=_lauf, args=(aid, ordner, frage, cfg), daemon=True).start()
    return aid


def _lauf(aid: int, ordner: Path, frage: str, cfg: dict) -> None:
    def darf_senden() -> bool:
        return db.analyse_setzen(aid, status="laeuft")  # False = nicht mehr aktiv

    def fortschritt(phasen: list) -> bool:
        with fall_sperre:
            if not db.analyse_setzen(aid, phasen=phasen):
                return False
            try:
                fee_memory.distill(ordner, phasen[-1]["name"], phasen[-1]["output"])
            except Exception:  # noqa: BLE001 – Memory darf Workflow nie brechen
                pass
        return True

    with _nacheinander:
        try:
            with fall_sperre:
                if not darf_senden():
                    return  # schon vor dem Start abgebrochen
                fee_memory.all_entries(ordner)  # übernimmt eine alte memory.jsonl in die DB
            r = agent.run_workflow(frage, kontext(ordner), cfg, mandate_dir=ordner,
                                   fortschritt=fortschritt, darf_senden=darf_senden)
            if r.get("abgebrochen"):
                return
            if r.get("fehler"):
                db.analyse_setzen(aid, status="fehler", fehler=r["fehler"])
            else:
                db.analyse_setzen(aid, status="fertig", ergebnis=r["final"])
        except Exception as e:  # noqa: BLE001 – sonst hinge die Analyse ewig auf "läuft"
            db.analyse_setzen(aid, status="fehler", fehler=f"Unerwarteter Fehler: {e}")
