"""KI-Analysen im Hintergrund, mit gespeichertem Fortschritt.

shortcut: eine Analyse zur Zeit im selben Prozess. Für parallele Analysen oder
mehrere Serverprozesse wäre eine eigene Warteschlange nötig.
"""
import threading
from datetime import date
from pathlib import Path
from urllib.error import URLError

from . import agent, db, freigabe, netconfig
from . import fristen as fee_fristen
from . import memory as fee_memory

_nacheinander = threading.Lock()  # schont lokale Modelle

# Verhindert Archivieren, Widerruf und neue KI-Einstellungen, während eine Analyse
# startet oder Falldaten schreibt. Nur kurz halten, nie während eines Modellaufrufs.
# Reihenfolge: _nacheinander → fall_sperre → Datenbank-Transaktion.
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


def starten(ordner: Path, frage: str, art: str, nutzer: str,
            bestaetigt: int | None = None) -> tuple | None:
    """Analyse im Hintergrund starten: (ID, Ziel) oder None, wenn schon eine läuft.

    Löst freigabe.Gesperrt aus, wenn das Ziel nicht genutzt werden darf. Der Aufrufer
    hält fall_sperre und hat darunter geprüft, dass der Ordner existiert.
    """
    neu = db.analyse_neu(ordner.name, nutzer, frage, art, bestaetigt)
    if neu is not None:
        aid, ziel = neu
        threading.Thread(target=_lauf, args=(aid, ordner, frage, ziel), daemon=True).start()
    return neu


def _lauf(aid: int, ordner: Path, frage: str, ziel: dict) -> None:
    def darf_senden() -> bool:
        return db.analyse_darf_senden(aid, ziel)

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
            r = agent.run_workflow(frage, kontext(ordner), ziel, mandate_dir=ordner,
                                   fortschritt=fortschritt, darf_senden=darf_senden)
            if r.get("abgebrochen"):
                return
            if r.get("fehler"):
                db.analyse_setzen(aid, status="fehler", fehler=r["fehler"])
            else:
                db.analyse_setzen(aid, status="fertig", ergebnis=r["final"])
        except freigabe.Gesperrt as e:
            db.analyse_setzen(aid, status="fehler", fehler=str(e))
        except Exception as e:  # noqa: BLE001 – sonst hinge die Analyse ewig auf "läuft"
            db.analyse_setzen(aid, status="fehler", fehler=f"Unerwarteter Fehler: {e}")


def fristen_starten(ordner: Path, name: str, volltext: Path, art: str, nutzer: str,
                    bestaetigt: int | None = None) -> tuple | None:
    """KI sucht Fristen in einem Dokument. Wie starten(): gleiche Sperren und Prüfungen."""
    neu = db.analyse_neu(ordner.name, nutzer, f"Fristen mit KI suchen: {name}", art,
                         bestaetigt, auftrag="fristen")
    if neu is not None:
        aid, ziel = neu
        threading.Thread(target=_fristen_lauf, args=(aid, ordner, volltext, ziel),
                         daemon=True).start()
    return neu


def _fristen_lauf(aid: int, ordner: Path, volltext: Path, ziel: dict) -> None:
    with _nacheinander:
        try:
            with fall_sperre:
                if not db.analyse_darf_senden(aid, ziel):
                    return
            text = volltext.read_text(encoding="utf-8", errors="replace")
            stand = date.fromtimestamp(volltext.stat().st_mtime)  # wie fristen.auto_eintragen
            system, frage, gekuerzt = fee_fristen.ki_anfrage(text)
            # Ein einziger Aufruf; lokal auf der CPU gemessen 2 bis 3 Minuten (docs/INSTALLATION.md)
            zeit = 180 if netconfig.endpoint_extern(ziel["endpoint"]) else 900
            try:
                antwort = agent.llm_chat(ziel["endpoint"], ziel["model"], system, frage,
                                         ziel.get("api_key", ""), timeout=zeit)
            except (TimeoutError, URLError) as e:
                grund = "Zeitgrenze überschritten" if "timed out" in str(e) else str(e)
                db.analyse_setzen(aid, status="fehler", fehler=f"KI nicht erreichbar: {grund}")
                return
            gut, verworfen = fee_fristen.ki_pruefen(antwort, text, stand)
            with fall_sperre:
                # Abgebrochen oder Freigabe widerrufen: Antwort verwerfen, nichts speichern
                if not db.analyse_darf_senden(aid, ziel):
                    return
                neu = sum(not db.add_frist(ordner.name, f["datum"], f["text"]).get("duplikat")
                          for f in gut)
                db.analyse_setzen(aid, status="fertig", ergebnis=_bericht(gut, neu, verworfen, gekuerzt))
        except (freigabe.Gesperrt, ValueError) as e:  # Meldungen für Nutzer
            db.analyse_setzen(aid, status="fehler", fehler=str(e))
        except Exception as e:  # noqa: BLE001 – sonst hinge der Auftrag ewig auf "läuft"
            db.analyse_setzen(aid, status="fehler", fehler=f"Unerwarteter Fehler: {e}")


def _bericht(gut: list, neu: int, verworfen: list, gekuerzt: bool) -> str:
    zeilen = [f"{len(gut)} Vorschläge geprüft, {neu} neu unter Fristen eingetragen "
              "(„KI, ungeprüft“; nicht im Portal, erst nach eigener Prüfung verwenden)."]
    zeilen += [f"- {f['datum']}: {f['text']}" for f in gut]
    if verworfen:
        zeilen += ["", "Verworfen:"] + [f"- {v}" for v in verworfen]
    if gekuerzt:
        zeilen += ["", f"Nur die ersten {fee_fristen.KI_ZEICHEN:,} Zeichen des Dokuments wurden "
                   "geprüft.".replace(",", ".")]
    zeilen += ["", "Fehlende Fristen sind möglich: Das Dokument selbst lesen."]
    return "\n".join(zeilen)
