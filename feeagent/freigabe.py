"""KI-Ziele (lokal, cloud) und Regeln für die Cloud-Freigabe je Fall.

Rechnet nur und greift nie auf die Datenbank zu. So kann db.py dieselben
Regeln innerhalb einer Transaktion anwenden.
"""
import os
from urllib.parse import urlsplit

from . import netconfig

# In Docker die lokale KI im selben Gerät (Profil ki-lokal), sonst llama.cpp auf diesem Rechner
STANDARD = {"endpoint": os.environ.get("FEE_KI_LOKAL_URL") or "http://localhost:8080/v1",
            "model": os.environ.get("FEE_KI_LOKAL_MODELL") or "local-model"}
FELDER = ("endpoint", "model", "api_key")
CLOUD_MODELL = (":cloud", "-cloud")  # Ollama leitet solche Modelle an die Cloud weiter


class Gesperrt(Exception):
    """KI-Nutzung nicht erlaubt. Die Meldung ist für Nutzer bestimmt."""


def ziele(cfg: dict) -> dict:
    """Beide Ziele aus den gespeicherten Einstellungen, ohne etwas zu schreiben.

    Fehlt cloud_endpoint, stammen die Einstellungen von einer älteren Version mit
    nur einem Ziel. Ist es extern oder ein Cloud-Modell, bleibt „lokal" leer.
    """
    def ziel(art: str, quelle: dict, vorsatz: str = "") -> dict:
        z = {f: (quelle.get(vorsatz + f) or "").strip() for f in FELDER}
        # Ein Schlüssel ohne Adresse könnte sonst später bei einem anderen Anbieter landen
        return {"art": art, **(z if z["endpoint"] else dict.fromkeys(FELDER, ""))}

    if "cloud_endpoint" in cfg:
        return {"lokal": ziel("lokal", cfg), "cloud": ziel("cloud", cfg, "cloud_")}
    if "endpoint" not in cfg:
        cfg = {**STANDARD, **cfg}
    alt = ziel("lokal", cfg)
    cloud = netconfig.endpoint_extern(alt["endpoint"]) or ist_cloud_modell(alt["model"])
    return {"lokal": ziel("lokal", {} if cloud else cfg),
            "cloud": ziel("cloud", cfg if cloud else {})}


def ist_cloud_modell(modell: str) -> bool:
    return modell.strip().lower().endswith(CLOUD_MODELL)


def fehler(ziel: dict) -> str:
    """Grund, warum das Ziel nicht nutzbar ist ("" = nutzbar)."""
    lokal = ziel["art"] == "lokal"
    if not ziel["endpoint"]:
        return f"Es ist kein {'lokales Modell' if lokal else 'Cloud-Modell'} eingerichtet."
    if grund := netconfig.endpoint_fehler(ziel["endpoint"], lokal):
        return grund
    if not ziel["model"].isprintable():
        return "Der Modellname enthält ungültige Zeichen."
    if lokal and ist_cloud_modell(ziel["model"]):
        return "Dieses Modell läuft in der Cloud und gehört in den Bereich Cloud."
    if not lokal and not ziel["model"]:
        return "Für das Cloud-Ziel fehlt der Modellname."
    return ""


def host(ziel: dict) -> str:
    try:
        return urlsplit(ziel["endpoint"]).hostname or ""
    except ValueError:
        return ""


def _anbieter(endpoint: str) -> tuple:
    try:
        u = urlsplit(endpoint)
        return u.scheme, u.hostname, u.port or {"http": 80, "https": 443}.get(u.scheme)
    except ValueError:
        return ()


def schluessel_fehler(ziel: dict, bekannte: list) -> str:
    """Ein Schlüssel darf nie an einen anderen Anbieter gehen als den bekannten."""
    besitzer = [_anbieter(z["endpoint"]) for z in bekannte
                if ziel["api_key"] and z["api_key"] == ziel["api_key"]]
    if besitzer and _anbieter(ziel["endpoint"]) not in besitzer:
        return ("Dieser API-Key gehört zu einem anderen Anbieter. "
                "Bitte den passenden Key eintragen.")
    return ""


def text(ziel: dict) -> str:
    return (f"Ich bestätige: Die Kanzlei hat für diesen Fall die Übermittlung an {host(ziel)} "
            f"(Modell {ziel['model']}) rechtlich geklärt, insbesondere § 203 StGB, § 43e BRAO, "
            "DSGVO und Anbietervertrag. FEE-Agent speichert nur diese Bestätigung und prüft "
            "nicht, ob die Nutzung zulässig ist.")
