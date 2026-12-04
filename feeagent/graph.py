"""FEE-Agent graph – Mandats-Wissensgraph.

Vorbild: Graphify. Extrahiert Entitäten (Normen, Daten, Beträge, Beteiligte)
aus Dokumenten-Volltexten und stellt sie als abfragbaren Graph bereit –
Subagenten lesen den Graph statt ganzer Dokumente (Token-Ersparnis).
"""
import json
import re
from pathlib import Path

RE_NORM = re.compile(r"§\s?\d+[a-z]?(?:\s?(?:Abs\.|Absatz)\s?\d+)?"
                     r"(?:\s?S\.\s?\d+)?\s?(?:BGB|StGB|SGB\s?[IVX]+|AO|ZPO|StPO|"
                     r"KSchG|BUrlG|ArbZG|AGG|BetrVG|UWG|GWB|RVG|GKG|MiLoG|EGBGB)\b")
RE_DATE = re.compile(r"\b(\d{1,2}\.\d{1,2}\.\d{2,4}|\d{4}-\d{2}-\d{2})\b")
RE_AMOUNT = re.compile(r"(\d[\d.,]*)\s?(?:€|EUR|Euro)(?![A-Za-z])")
# Aktenzeichen: "123 C 456/26", "12 O 345/25", "5 S 67/2026", "VG 3 K 123/24"
RE_AZ = re.compile(r"\b(?:\d{1,3}\s?[A-Z]{1,3}\s?\d{1,3}\/\d{2,4}|"
                   r"[A-Z]{2,8}\s?[A-Z]{0,3}\s?\d{1,3}\s?\/\s?\d{2,4})\b")


def _funde(regex, text: str) -> dict:
    """Wert → Textstelle des ersten Treffers (für „wo steht das?")."""
    out = {}
    for m in regex.finditer(text):
        # „§626 BGB" und „§ 626 BGB" sind derselbe Begriff
        wert = re.sub(r"§\s*", "§ ", " ".join(m.group(1 if regex.groups else 0).split()))
        if wert not in out:
            out[wert] = " ".join(text[max(0, m.start() - 60):m.end() + 60].split())
            if len(out) >= 200:  # shortcut: je Dokument und Art höchstens 200 Begriffe, sonst friert die Anzeige bei Tabellen ein
                break
    return out


def build(mandate_dir: Path, namen=()) -> dict:
    """Extrahiert Entitäten aus allen Volltexten des Mandats. namen: Kontakte des Falls."""
    arten = (("normen", RE_NORM, "Norm:{}", "erwähnt"), ("daten", RE_DATE, "Datum:{}", "datiert"),
             ("betraege", RE_AMOUNT, "Betrag:{} €", "beträgt"), ("aktenzeichen", RE_AZ, "Az:{}", "nennt"))
    # Nur als ganzes Wort („Lang" nicht in „langfristig"), Zeilenumbruch im Namen zählt als Leerzeichen
    beteiligte = [(n, re.compile(r"(?<!\w)" + r"\s+".join(map(re.escape, n.split())) + r"(?!\w)", re.I))
                  for n in dict.fromkeys(" ".join(x.split()) for x in namen) if len(n) >= 3]
    nodes: dict = {"normen": set(), "daten": set(), "betraege": set(),
                   "aktenzeichen": set(), "beteiligte": set(), "dokumente": set()}
    edges: list = []
    dok_dir = mandate_dir / "dokumente"
    if not dok_dir.exists():
        return {"nodes": {k: sorted(v) for k, v in nodes.items()}, "edges": edges}

    for doc in sorted(dok_dir.glob("*.txt")) + sorted(dok_dir.glob("*.csv")):
        try:
            text = doc.read_text(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            continue
        nodes["dokumente"].add(doc.stem)
        for gruppe, regex, ziel, art in arten:
            for wert, stelle in _funde(regex, text).items():
                nodes[gruppe].add(wert)
                edges.append({"von": doc.stem, "nach": ziel.format(wert), "art": art, "stelle": stelle})
        for name, regex in beteiligte:
            if stelle := _funde(regex, text):
                nodes["beteiligte"].add(name)
                edges.append({"von": doc.stem, "nach": f"Beteiligte:{name}", "art": "nennt",
                              "stelle": next(iter(stelle.values()))})

    return {"nodes": {k: sorted(v) for k, v in nodes.items()}, "edges": edges}


def summary(graph: dict, max_chars: int = 2500) -> str:
    """Kompakte Text-Sicht des Graphen als Subagenten-Kontext."""
    n = graph.get("nodes", {})
    lines = ["Mandats-Wissensgraph (aus Dokumenten extrahiert):"]
    if n.get("dokumente"):
        lines.append("Dokumente: " + ", ".join(n["dokumente"]))
    if n.get("normen"):
        lines.append("Erwähnte Normen: " + ", ".join(dict.fromkeys(n["normen"])))
    if n.get("daten"):
        lines.append("Daten: " + ", ".join(sorted(set(n["daten"]))[:15]))
    if n.get("betraege"):
        lines.append("Beträge (€): " + ", ".join(sorted(set(n["betraege"]))[:15]))
    if n.get("aktenzeichen"):
        lines.append("Aktenzeichen: " + ", ".join(n["aktenzeichen"]))
    out = "\n".join(lines)
    return out[:max_chars]


def save(mandate_dir: Path, namen=()) -> dict:
    g = build(mandate_dir, namen)
    (mandate_dir / "graph.json").write_text(
        json.dumps(g, ensure_ascii=False, indent=1), encoding="utf-8")
    return g
