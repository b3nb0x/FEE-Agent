"""F.E.E. Master Agent – eigenständiger Agenten-Kern.

Orchestriert Subagenten (Analyse → Planung → Recherche → Prüfung → Darstellung)
über einen OpenAI-kompatiblen Endpoint (z. B. lokaler llama.cpp-Server).
"""
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

from . import graph as fee_graph
from . import memory as fee_memory
from . import netconfig

BASE = Path(__file__).resolve().parent.parent
SUBAGENTS_DIR = BASE / "subagents"
MANDATE_DIR = Path(os.environ.get("FEE_MANDATE_DIR", Path.home() / "FEE-Mandate"))

DISCLAIMER = (
    "> ⚠️ Diese Ausarbeitung ist eine unverbindliche, automatisierte Vorab-Information "
    "und **keine Rechtsberatung** im Sinne des Rechtsdienstleistungsgesetzes (RDG). "
    "Für eine verbindliche Einschätzung – insbesondere bei laufenden Fristen, hohem "
    "Streitwert oder Straf-/Verwaltungsverfahren – konsultiere eine Anwältin oder einen "
    "Anwalt. Bei geringem Einkommen: Beratungshilfe (§ 1 BerHG) über die örtliche "
    "Rechtsantragsstelle."
)

# Phasen des Master-Workflows (WORKFLOW.md)
PHASES = [
    ("analyse", "Strukturiere den folgenden Sachverhalt: Fakten chronologisch, "
               "Beteiligte mit Rollen, Dokumente, offene Lücken, Risikokennzeichnung. "
               "Keine rechtliche Bewertung."),
    ("planung", "Erstelle Prüf-/Verfahrensplan: zu prüfende Ansprüche und Normen "
                "(Prüfreihenfolge), relevante Fristen (⚠️ immer mit Warnhinweis), "
                "zuständiger Rechtsweg, Arbeitspakete, Dringlichkeit."),
    ("recherche", "Recherchiere und verifiziere die zentralen Normen und die relevante "
                  "Rechtsprechung zu dem geplanten Prüfungsgegenstand mit exakten "
                  "Fundstellen. Du hast KEINEN Zugriff auf Gesetzes- oder "
                  "Urteilsdatenbanken: Kennzeichne jede Fundstelle als "
                  "'⚠️ UNVERIFIZIERT' und erfinde keine Aktenzeichen."),
    ("pruefung", "Prüfe die zentralen Ansprüche im Gutachtenstil (Obersatz, Definition, "
                 "Subsumtion, Ergebnis) auf Basis von Analyse, Plan und Recherche. "
                 "Zeige bei Streitfragen die Gegenansicht."),
    ("darstellung", "Erstelle die finale rechtliche Darstellung: Zusammenfassung → "
                    "Sachverhalt → rechtliche Würdigung → Handlungsempfehlungen "
                    "(nach Dringlichkeit) → offene Fragen. Beende wörtlich mit dem "
                    "Haftungshinweis."),
]


WARNUNG = ("⚠️ **Achtung:** Dieses Ergebnis enthält Fundstellen ohne Kennzeichnung. "
           "ALLE Fundstellen sind UNVERIFIZIERT und müssen selbst geprüft werden.")
RE_FUNDSTELLE = re.compile(r"§|\bArt\.\s*\d|\bAz\.|\b[IVX]+ Z[RBS] \d+/\d+")


def fundstellen_offen(text: str) -> bool:
    """True, wenn Fundstellen genannt, aber nirgends als unverifiziert markiert sind.

    shortcut: prüft nur, ob die Markierung überhaupt vorkommt, nicht je Fundstelle.
    Für mehr wäre ein Abgleich mit einer Rechtsdatenbank nötig.
    """
    text = text.replace(DISCLAIMER, "")
    return bool(RE_FUNDSTELLE.search(text)) and "UNVERIFIZIERT" not in text.upper()


def load_soul(name: str) -> str:
    p = SUBAGENTS_DIR / name / "SOUL.md"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def llm_chat(endpoint: str, model: str, system: str, user: str,
             api_key: str = "", timeout: int = 600) -> str:
    """Aufruf eines OpenAI-kompatiblen /chat/completions-Endpoints."""
    url = endpoint.rstrip("/") + "/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0.2,
        "stream": False,
    }
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(), headers=headers, method="POST")
    with netconfig.http_oeffnen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode())
    content = data["choices"][0]["message"]["content"]
    # manche Provider liefern content als Liste von Blöcken statt String
    if isinstance(content, list):
        content = "".join(c.get("text", "") for c in content
                          if isinstance(c, dict))
    if not content:
        raise ValueError("Modell lieferte eine leere Antwort")
    return content


def ki_grund(e: Exception) -> str:
    """Fehler beim KI-Aufruf in Worten für die Kanzlei, ohne Python-Meldung."""
    if "timed out" in str(e) or isinstance(e, TimeoutError):
        return "Zeitgrenze überschritten"
    if isinstance(e, urllib.error.HTTPError):
        return f"das Modell meldet Fehler {e.code}, bitte Modellname und Zugang prüfen"
    if isinstance(e, (urllib.error.URLError, ConnectionError)):
        return "Modell nicht erreichbar, bitte auf der Statusseite „Lokale KI“ prüfen"
    return str(e)


def lokale_ki() -> dict | None:
    """Lokale KI im selben Gerät (Docker-Profil ki-lokal). None = nicht eingerichtet."""
    url = os.environ.get("FEE_KI_LOKAL_URL", "")
    if not url:
        return None
    # /health steht neben /v1 und antwortet auch während einer laufenden Analyse
    req = urllib.request.Request(url.rstrip("/").removesuffix("/v1") + "/health")
    try:
        with netconfig.http_oeffnen(req, timeout=2, proxy=False) as r:
            erreichbar = r.status == 200
    except (OSError, ValueError):  # auch 503: Modell lädt noch oder fehlt
        erreichbar = False
    return {"endpoint": url, "modell": os.environ.get("FEE_KI_LOKAL_MODELL", ""),
            "erreichbar": erreichbar}


class Abgebrochen(Exception):
    """Die Analyse ist nicht mehr aktiv."""


def run_workflow(question: str, mandate_ctx: str, settings: dict,
                 mandate_dir: Path = None, fortschritt=None, *, darf_senden) -> dict:
    """Führt den 6-Phasen-Workflow aus. Liefert {phases: [{name, output}], final}.

    fortschritt(phases) wird nach jedem Schritt aufgerufen und speichert ihn.
    darf_senden() wird direkt vor jedem Modellaufruf gefragt. Liefert eines
    der beiden False, endet der Workflow sofort. Löst darf_senden() einen
    Fehler aus, wird nichts gesendet und der Workflow meldet ihn.

    Nutzt Mandats-Memory (frühere Sitzungen) und den Mandats-Wissensgraph
    (aus Dokumenten extrahierte Normen/Daten/Beträge) als Kontext.
    """
    phases = []
    extra = ""
    if mandate_dir is not None:
        mem = fee_memory.context(mandate_dir)
        if mem:
            extra += "\n\n" + mem
        g = fee_graph.build(mandate_dir)
        gs = fee_graph.summary(g)
        if "Dokumente:" in gs:
            extra += "\n\n" + gs
    context = f"Mandat-Kontext:\n{mandate_ctx}{extra}\n\nNutzer-Anliegen:\n{question}"

    def fragen(system: str, user: str) -> str:
        if not darf_senden():
            raise Abgebrochen
        # Lokal auf einer CPU: lange Fälle brauchen je Schritt mehrere Minuten, eine zweite
        # Analyse wartet, bis die erste fertig ist (gemessen: docs/INSTALLATION.md)
        zeit = 600 if netconfig.endpoint_extern(settings["endpoint"]) else 1800
        return llm_chat(settings["endpoint"], settings["model"], system, user,
                        settings.get("api_key", ""), timeout=zeit)

    for name, instruction in PHASES:
        system = load_soul(name)
        user = f"{instruction}\n\n---\n\n{context}"
        try:
            out = fragen(system, user)
            if name in ("recherche", "pruefung", "darstellung") and fundstellen_offen(out):
                # WORKFLOW.md: bei Mängeln genau einmal nachbessern lassen
                out = fragen(
                    system,
                    f"{user}\n\n--- Dein Entwurf: ---\n{out}\n\nMangel: Fundstellen sind nicht "
                    "gekennzeichnet. Gib den Text vollständig neu aus und markiere jede "
                    "Fundstelle mit '⚠️ UNVERIFIZIERT'. Erfinde nichts.")
                if fundstellen_offen(out):
                    out = f"{WARNUNG}\n\n{out}"
        except Abgebrochen:
            return {"phases": phases, "final": "", "abgebrochen": True}
        except Exception as e:  # noqa: BLE001
            # Nie auf einer Fehlermeldung als "Ergebnis" weiterarbeiten
            return {"phases": phases, "final": "",
                    "fehler": f"Schritt „{name}“ fehlgeschlagen: {ki_grund(e)}"}
        phases.append({"name": name, "output": out})
        if fortschritt and fortschritt(phases) is False:
            return {"phases": phases, "final": "", "abgebrochen": True}
        context = f"{context}\n\n--- Ergebnis Subagent {name}: ---\n{out}"

    final = phases[-1]["output"] if phases else ""
    if DISCLAIMER not in final:
        final = final.rstrip() + "\n\n" + DISCLAIMER
    return {"phases": phases, "final": final}


# ---------------------------------------------------------------- Mandate

def mandate_path(slug: str) -> Path:
    # slug gegen Pfad-Traversal härten ("../x" darf nicht raus aus MANDATE_DIR)
    name = Path(slug).name
    if name in ("", "..", "_archiv"):
        name = "_ungueltig"  # reserviert, wird nie angelegt
    return MANDATE_DIR / name


def kanzlei_ordner() -> Path:
    """Rechnungen an die Kanzlei, ohne Fall. Liegt im Archiv, weil dort auch ältere
    Versionen ihn sichern, aber weder als Fall öffnen noch anlegen oder löschen können."""
    return MANDATE_DIR / "_archiv" / "kanzlei-rechnungen"


def list_mandates() -> list:
    out = []
    if MANDATE_DIR.exists():
        for p in sorted(MANDATE_DIR.iterdir()):
            if p.is_dir() and (p / "MANDAT.md").exists():
                fristen = []
                f = p / "fristen.md"
                if f.exists():
                    fristen = re.findall(r"^\|\s*([\d\-\.]{8,10})", f.read_text(
                        encoding="utf-8"), re.M)
                out.append({"slug": p.name, "naechste_frist": fristen[0] if fristen else "",
                            "status": "aktiv" if not (p / "ABGESCHLOSSEN").exists()
                            else "abgeschlossen"})
    return out


def create_mandate(slug: str, anzeigename: str) -> Path:
    """Legt ein neues Mandat an. FileExistsError, wenn der Name (auch im
    Archiv) vergeben ist – DB-Einträge hängen am Namen und würden sonst
    in das neue Mandat übergehen."""
    slug = re.sub(r"[^A-Za-z0-9_\-]", "-", slug)[:100]
    p = mandate_path(slug)
    archiv = MANDATE_DIR / "_archiv"
    if p.name == "_ungueltig" or (archiv.exists() and any(
            re.fullmatch(re.escape(slug) + r"-\d{10,}", a.name) for a in archiv.iterdir())):
        raise FileExistsError(slug)
    p.mkdir(parents=True)
    for sub in ("eingang", "dokumente", "notizen"):
        (p / sub).mkdir()
    (p / "MANDAT.md").write_text(
        f"# MANDAT: {slug}\n\nAnzeigename: {anzeigename}\n\n"
        "## Sachverhalt\n\n- \n\n## Offene Punkte\n\n- \n",
        encoding="utf-8")
    (p / "fristen.md").write_text(
        "| Frist | Grund | Norm | Aktion | Status |\n|---|---|---|---|---|\n"
        "\n⚠️ Orientierung, keine verbindliche Fristberechnung – anwaltlich prüfen lassen.\n",
        encoding="utf-8")
    return p
