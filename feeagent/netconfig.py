"""FEE-Agent netconfig – erkanntes Netzwerk freigeben, andere sperren.

Beim Start wird das lokale Interface ermittelt (IP + Subnetz). Der Server
bindet an alle Interfaces, die Middleware lässt nur Clients aus den
vertrauten Netzen zu. Default: erkanntes /24 + Docker-Bridge-Bereiche
(172.16.0.0/12, 192.168.0.0/16 – Container-NAT-Adressen).
Zusätzlich per Env: FEE_TRUSTED_NETS="10.0.0.0/24,192.168.1.0/24"
(ohne Maske gilt /24).

Hinter einem Proxy (FEE_PROXY_IP gesetzt, so immer in Docker) gilt das alles nicht:
Dort sind nur die Netze aus FEE_TRUSTED_NETS erlaubt. Fehler darin sperren alles.
"""
import ipaddress
import os
import re
import socket
import urllib.request
from urllib.error import HTTPError
from urllib.parse import urlsplit

_PREFIX_LEN = 24
_DOCKER_NETS = ("172.16.0.0/12", "192.168.0.0/16")
# Eigene Liste: is_private enthält auch 0.0.0.0, Link-Local, Teredo und reservierte Netze.
# IPv4 in IPv6 (::ffff:…) steht bewusst nicht darin und gilt als extern.
_LOKALE_NETZE = [ipaddress.ip_network(n) for n in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128", "fc00::/7")]
# Nur einfaches host[:port]: sonst könnten urlsplit und urllib verschiedene Hosts lesen
_RE_NETLOC = re.compile(r"([\w.-]+|\[[\da-f:.]+\])(:\d*)?", re.I | re.A)
# Das System liest auch 134744072 oder 0x08080808 als IP-Adresse
_RE_NUMERISCH = re.compile(r"(.*\.)?(\d+|0x[\da-f]*)\.?|.*:.*")


def _netz(eintrag: str):
    if "/" not in eintrag:
        eintrag += f"/{_PREFIX_LEN}"
    return ipaddress.ip_network(eintrag, strict=False)


def _trusted_nets(subnetz_ip: str) -> list:
    """Erlaubte Netze: erkanntes Netz + Docker + Env-Liste."""
    netze = [_netz(subnetz_ip)] + [_netz(n) for n in _DOCKER_NETS]
    for eintrag in os.environ.get("FEE_TRUSTED_NETS", "").split(","):
        if eintrag.strip():
            try:
                netze.append(_netz(eintrag.strip()))
            except ValueError:
                pass  # ungültiger Eintrag gibt kein Netz frei
    return netze


def proxy_adresse() -> str | None:
    """Nur diesem Absender glaubt FEE-Agent X-Forwarded-*. None = Betrieb ohne Proxy.
    Auch ein leerer Wert ist ein Fehler, sonst gälten still die offeneren Regeln."""
    wert = os.environ.get("FEE_PROXY_IP")
    if wert is None:
        return None
    try:
        return str(ipaddress.ip_address(wert.strip()))
    except ValueError:
        raise ValueError("FEE_PROXY_IP muss genau eine IP-Adresse sein. "
                         "In Docker nur mit docker compose starten.") from None


def proxy_regeln() -> tuple:
    """(erlaubte Netze, nie erlaubte Adressen) hinter dem Proxy. Jeder Fehler: ValueError.
    Nur FEE_TRUSTED_NETS gilt. Ohne Maske ist dort genau eine Adresse gemeint."""
    netze = []
    for eintrag in filter(None, map(str.strip, os.environ.get("FEE_TRUSTED_NETS", "").split(","))):
        try:
            netze.append(ipaddress.ip_network(eintrag))
        except ValueError:
            raise ValueError(f"FEE_TRUSTED_NETS: „{eintrag}“ ist kein gültiges Netz. "
                             "Richtig ist z. B. 192.168.1.0/24.") from None
        if netze[-1].prefixlen == 0:
            raise ValueError(f"FEE_TRUSTED_NETS: „{eintrag}“ würde alle Geräte zulassen.")
    if not netze:
        raise ValueError("FEE_TRUSTED_NETS ist leer.")
    gesperrt = {ipaddress.ip_address(proxy_adresse())}
    if "FEE_GATEWAY_IP" in os.environ:
        try:
            # Docker kann viele Geräte durch diese Adresse ersetzen: nie als ein Gerät zulassen
            gesperrt.add(ipaddress.ip_address(os.environ["FEE_GATEWAY_IP"].strip()))
        except ValueError:
            raise ValueError("FEE_GATEWAY_IP muss genau eine IP-Adresse sein.") from None
    return netze, gesperrt


def lan_info() -> dict:
    # Im Docker-Container wäre die eigene IP die Docker-Bridge (172.18.x) –
    # deshalb Host-IP per Env vorgeben: FEE_HOST_IP=<NAS/LAN-IP>
    env_ip = os.environ.get("FEE_HOST_IP", "").strip()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ip = env_ip or s.getsockname()[0]
    except OSError:
        ip = env_ip or "127.0.0.1"
    finally:
        s.close()
    return {"ip": ip, "subnetz": str(_netz(ip))}


def endpoint_gueltig(url: str) -> bool:
    """Nur http(s) mit Host – urllib würde sonst auch file:// öffnen."""
    try:
        u = urlsplit(url)
        return u.scheme in ("http", "https") and bool(u.hostname)
    except ValueError:
        return False


def endpoint_fehler(url: str, lokal: bool) -> str:
    """Grund, warum der Endpoint für dieses Ziel nicht erlaubt ist ("" = erlaubt)."""
    try:
        netloc, _ = urlsplit(url).netloc, urlsplit(url).port  # .port prüft auch den Wert
    except ValueError:
        return "Der Endpoint ist ungültig"
    if not endpoint_gueltig(url):
        return "Endpoint muss mit http:// oder https:// beginnen"
    if not _RE_NETLOC.fullmatch(netloc) or not url.isprintable() or set(url) & set("?# \\"):
        return ("Der Endpoint darf nur aus Adresse, Port und Pfad bestehen "
                "(ohne Zugangsdaten, „?“ und „#“)")
    if lokal and endpoint_extern(url):
        return "Dieser Endpoint ist nicht lokal. Externe Dienste gehören in den Bereich Cloud."
    if not lokal and not url.lower().startswith("https://") and endpoint_extern(url):
        return "Der Cloud-Endpoint muss mit https:// beginnen"
    return ""


def _lokale_hosts() -> set:
    """localhost und die in FEE_LOKALE_HOSTS ausdrücklich freigegebenen Namen."""
    namen = {n.strip().lower() for n in os.environ.get("FEE_LOKALE_HOSTS", "").split(",")}
    return {"localhost"} | {n for n in namen if n and not _RE_NUMERISCH.fullmatch(n)}


def endpoint_extern(url: str) -> bool:
    """True, wenn Daten das eigene Netz verlassen können (im Zweifel True).

    Ohne DNS-Abfrage: Die Antwort könnte sich bis zum Senden ändern.
    """
    if not endpoint_gueltig(url) or not _RE_NETLOC.fullmatch(urlsplit(url).netloc):
        return True
    host = urlsplit(url).hostname
    try:
        ip = ipaddress.ip_address(host)
        return not any(ip in n for n in _LOKALE_NETZE)
    except ValueError:
        return host not in _lokale_hosts()


class _KeineUmleitung(urllib.request.HTTPRedirectHandler):
    """Eine Umleitung bekäme sonst den API-Key und könnte ins Internet führen."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise HTTPError(req.full_url, code, "Umleitung abgelehnt", headers, fp)


def http_oeffnen(req: urllib.request.Request, timeout: float, proxy: bool = True):
    """Anfrage an KI oder Paperless: ohne Umleitungen, lokal und mit proxy=False ohne Proxy."""
    handler = [_KeineUmleitung]
    if not proxy or not endpoint_extern(req.full_url):
        handler.append(urllib.request.ProxyHandler({}))  # Proxy-Variablen ignorieren
    return urllib.request.build_opener(*handler).open(req, timeout=timeout)


def client_allowed(client_ip: str, subnetz_ip: str) -> bool:
    try:
        ip = ipaddress.ip_address(client_ip)
    except ValueError:
        return False
    if "FEE_PROXY_IP" in os.environ:
        try:
            netze, gesperrt = proxy_regeln()
        except ValueError:  # server.py meldet den Grund beim Start
            return False
        return ip not in gesperrt and any(ip in n for n in netze)
    return ip.is_loopback or any(ip in n for n in _trusted_nets(subnetz_ip))
