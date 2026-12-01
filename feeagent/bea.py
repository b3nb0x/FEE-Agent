"""FEE-Agent beA-Bridge – Postausgang/Posteingang ohne eigene Signatur.

beA (besonderes elektronisches Anwaltspostfach) läuft über das zertifizierte
SAFE/OSCI-Protokoll der BRAK – dafür ist der offizielle beA-Client nötig
(BRAK-Zulassung + Software-Zertifikat). FEE-Agent übernimmt die Kanzlei-Seite:

- Postausgang: Entwurf (PDF + Metadaten) als beA-Nachricht in die Outbox
  (Default: ~/FEE-Mandate/<slug>/postausgang/bea-outbox/), bereit für den
  beA-Client zum Signieren/Senden.
- Posteingang: Ordner des beA-Clients (Default: ~/bea-inbox/) importieren –
  .eml/.pdf/.xml/.txt landen als Dokumente im Mandat (inkl. Auto-Fristen/AZ).
"""
import json
import os
import time
from pathlib import Path

BEA_INBOX = Path(os.environ.get("FEE_BEA_INBOX", Path.home() / "bea-inbox"))


def outbox_dir(mandate_dir: Path) -> Path:
    d = mandate_dir / "postausgang" / "bea-outbox"
    d.mkdir(parents=True, exist_ok=True)
    return d


def entwurf_erstellen(mandate_dir: Path, titel: str, pdf_text: str,
                     empfaenger: str = "", aktenzeichen: str = "") -> dict:
    """beA-Postausgang-Entwurf anlegen (JSON-Metadaten + Text als PDF-Platzhalter)."""
    out = outbox_dir(mandate_dir)
    basis = nr = time.strftime("%Y%m%d-%H%M%S")
    i = 1
    while (out / f"{nr}.json").exists():
        i += 1
        nr = f"{basis}-{i}"
    meta = {
        "bea": True, "status": "entwurf", "nr": nr,
        "titel": titel[:200], "empfaenger": empfaenger[:200],
        "aktenzeichen": aktenzeichen[:100],
        "erstellt": time.strftime("%Y-%m-%d %H:%M"),
    }
    (out / f"{nr}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1),
                                    encoding="utf-8")
    (out / f"{nr}.txt").write_text(pdf_text, encoding="utf-8")
    return meta


def outbox_liste(mandate_dir: Path) -> list:
    out = outbox_dir(mandate_dir)
    return sorted([json.loads(p.read_text(encoding="utf-8"))
                   for p in out.glob("*.json")],
                  key=lambda e: e["nr"], reverse=True)


def posteingang_importieren(mandate_dir: Path, inbox: Path = None) -> dict:
    """beA-Client-Posteingang importieren. Nur erfolgreich verarbeitete
    Nachrichten werden als gelesen markiert, Fehler werden gemeldet."""
    from . import ocr
    inbox = inbox or BEA_INBOX
    if not inbox.exists():
        return {"ok": False, "fehler": f"Posteingang nicht gefunden: {inbox}"}
    neu, fehlgeschlagen = 0, []
    for f in sorted(inbox.iterdir()):
        if f.name.startswith("_gelesen_") or \
                f.suffix.lower() not in (".eml", ".pdf", ".txt", ".xml", ".msg"):
            continue
        r = ocr.process_document(f, mandate_dir)
        if not r.get("ok"):
            fehlgeschlagen.append({"datei": f.name, "fehler": r.get("fehler", "")})
            continue
        neu += 1
        fehlgeschlagen += [{"datei": f"Anhang von {f.name}", "fehler": e}
                           for e in r["anhaenge_fehler"]]
        if r["hinweis"]:
            fehlgeschlagen.append({"datei": f.name, "fehler": r["hinweis"]})
        ziel, i = inbox / f"_gelesen_{f.name}", 1
        while ziel.exists():
            ziel = inbox / f"_gelesen_{i}_{f.name}"
            i += 1
        f.rename(ziel)
    return {"ok": True, "neu": neu, "fehlgeschlagen": fehlgeschlagen}
