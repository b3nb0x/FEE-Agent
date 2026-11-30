"""FEE-Agent netconfig – erkanntes Netzwerk freigeben, andere sperren.

Beim Start wird das lokale Interface ermittelt (IP + Subnetz). Der Server
bindet an alle Interfaces, die Middleware lässt nur Clients aus den
vertrauten Netzen zu. Default: erkanntes /24 + Docker-Bridge-Bereiche
(172.16.0.0/12, 192.168.0.0/16 – Container-NAT-Adressen).
Zusätzlich per Env: FEE_TRUSTED_NETS="10.0.0.0/24,192.168.1.0/24"
(ohne Maske gilt /24).
"""
import ipaddress
import os
import socket
from urllib.parse import urlsplit

_PREFIX_LEN = 24
_DOCKER_NETS = ("172.16.0.0/12", "192.168.0.0/16")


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


def endpoint_extern(url: str) -> bool:
    """True, wenn Daten das eigene Netz verlassen können (im Zweifel True)."""
    host = (urlsplit(url).hostname or "") if endpoint_gueltig(url) else ""
    try:
        ip = ipaddress.ip_address(host)
        return not (ip.is_private or ip.is_loopback)
    except ValueError:
        return not host or "." in host  # "localhost", "ollama" = lokal


def client_allowed(client_ip: str, subnetz_ip: str) -> bool:
    try:
        ip = ipaddress.ip_address(client_ip)
    except ValueError:
        return False
    return ip.is_loopback or any(ip in n for n in _trusted_nets(subnetz_ip))
