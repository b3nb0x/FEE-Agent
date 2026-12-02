"""E-Rechnungen mit dem offiziellen KoSIT-Validator prüfen (XRechnung 3.0).

Der Validator prüft Form und Regeln (EN 16931, XRechnung), nicht die steuerliche
Richtigkeit. Ohne Java oder Validator-Dateien gilt alles als „ungeprüft“ wie bisher.
"""
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from . import xmlpruefung

ZEIT = 60                     # Sekunden je Lauf
SPEICHER = "256m"             # Java-Speicher
MAX_MELDUNGEN = 30
MAX_TEXT = 300
_lauf = threading.BoundedSemaphore(1)  # Java braucht viel Speicher: nie zwei Läufe zugleich
_REP = "{http://www.xoev.de/de/validator/varl/1}"
_SZ = "{http://www.xoev.de/de/validator/framework/1/scenarios}"


def _orte() -> tuple:
    return Path(os.environ.get("FEE_KOSIT_JAR", "")), Path(os.environ.get("FEE_KOSIT_KONF", ""))


def verfuegbar() -> bool:
    jar, konf = _orte()
    return bool(shutil.which("java")) and jar.is_file() and (konf / "scenarios.xml").is_file()


def versionen() -> dict:
    """Aus Dateiname und scenarios.xml, ohne Java zu starten."""
    jar, konf = _orte()
    validator = re.search(r"\d+\.\d+\.\d+", jar.name)
    try:
        wurzel = ET.fromstring(_sicher((konf / "scenarios.xml").read_bytes()))
        konfiguration = f"{wurzel.findtext(_SZ + 'name')} ({wurzel.findtext(_SZ + 'date')})"
    except (OSError, ET.ParseError, xmlpruefung.XmlFehler):
        konfiguration = "unbekannt"
    return {"validator": f"KoSIT Validator {validator[0]}" if validator else "unbekannt",
            "konfiguration": konfiguration}


def _sicher(daten: bytes) -> bytes:
    xmlpruefung.text(daten)  # löst XmlFehler bei DOCTYPE, Entities oder kaputtem XML aus
    return daten


def _kurz(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT - 1] + "…"


def _bericht(daten: bytes) -> dict:
    """Ergebnis aus dem Report. documentData (Kopie der Rechnung) wird nicht gelesen."""
    wurzel = ET.fromstring(_sicher(daten))
    meldungen = {"error": [], "warning": []}
    for m in wurzel.iter(_REP + "message"):
        stufe = meldungen.get(m.get("level", ""))
        if stufe is not None and len(stufe) < MAX_MELDUNGEN:
            stufe.append({"regel": m.get("code") or m.get("id") or "", "text": _kurz(m.text or "")})
    akzeptiert = wurzel.find(f"{_REP}assessment/{_REP}accept") is not None
    return {"status": "akzeptiert" if akzeptiert else "abgelehnt",
            "fehler": meldungen["error"], "warnungen": meldungen["warning"]}


def _starten(befehl: list, ordner: str) -> None:
    subprocess.run(befehl, cwd=ordner, timeout=ZEIT, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, check=False,
                   env={"PATH": os.environ.get("PATH", ""), "HOME": ordner})


def pruefen(xml: bytes) -> dict:
    """Prüfergebnis; status: akzeptiert, abgelehnt, fehler (Prüfung gescheitert) oder ungeprueft."""
    ergebnis = {"zeit": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "sha256": hashlib.sha256(xml).hexdigest(), "fehler": [], "warnungen": []}
    if not verfuegbar():
        return {**ergebnis, "status": "ungeprueft", "grund": "KoSIT-Validator nicht eingerichtet"}
    ergebnis.update(versionen())
    try:
        _sicher(xml)
    except xmlpruefung.XmlFehler as e:  # nie an den Validator: DOCTYPE oder kaputtes XML
        return {**ergebnis, "status": "abgelehnt", "fehler": [{"regel": "XML", "text": str(e)}]}
    jar, konf = _orte()
    if not _lauf.acquire(timeout=2 * ZEIT):
        return {**ergebnis, "status": "fehler", "grund": "Eine andere Prüfung läuft noch"}
    try:
        with tempfile.TemporaryDirectory(prefix="fee-kosit-") as ordner:
            (Path(ordner) / "rechnung.xml").write_bytes(xml)
            # Ein Proxy, den es nicht gibt: Lädt Java doch etwas aus dem Netz, schlägt es fehl
            _starten(["java", f"-Xmx{SPEICHER}", "-XX:+UseSerialGC", "-XX:-UsePerfData",
                      f"-Djava.io.tmpdir={ordner}", "-Dhttp.proxyHost=127.0.0.1",
                      "-Dhttp.proxyPort=9", "-Dhttps.proxyHost=127.0.0.1", "-Dhttps.proxyPort=9",
                      "-jar", str(jar), "-s", str(konf / "scenarios.xml"), "-r", str(konf),
                      "-o", ordner, "rechnung.xml"], ordner)
            bericht = Path(ordner) / "rechnung-report.xml"
            if not bericht.is_file():
                return {**ergebnis, "status": "fehler", "grund": "Der Validator lieferte keinen Bericht"}
            return {**ergebnis, **_bericht(bericht.read_bytes())}
    except subprocess.TimeoutExpired:
        return {**ergebnis, "status": "fehler",
                "grund": f"Die Prüfung dauerte länger als {ZEIT} Sekunden"}
    except (OSError, ET.ParseError, xmlpruefung.XmlFehler):
        return {**ergebnis, "status": "fehler", "grund": "Validator nicht startbar oder Bericht unlesbar"}
    finally:
        _lauf.release()
