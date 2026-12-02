"""FEE-Agent starten: python -m feeagent.server (oder ./run.sh)."""
import os
import sys

from . import autosicherung, netconfig, paperless
from .app import app
from .schutz import LAN


async def _server_gemeinsam(configs: list) -> None:
    """Mehrere Ports, ein Prozess (gemeinsame Sitzungen). Endet einer, enden alle."""
    import asyncio
    import uvicorn
    server = [uvicorn.Server(c) for c in configs]
    tasks = [asyncio.create_task(s.serve()) for s in server]
    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for s in server:
        s.should_exit = True
    await asyncio.gather(*tasks)


def _proxy() -> dict:
    """Immer ausdrücklich: uvicorn glaubt X-Forwarded-* sonst jedem lokalen Programm."""
    adresse = netconfig.proxy_adresse()
    return {"proxy_headers": adresse is not None, "forwarded_allow_ips": adresse or []}


def main():
    import uvicorn
    try:
        # Ohne Zugriffsprotokoll: Es enthielte Portal-Links und Suchbegriffe (Docker hebt es auf)
        proxy = {**_proxy(), "access_log": False}
    except ValueError as e:
        sys.exit(f"FEHLER: {e}")
    if proxy["proxy_headers"]:
        try:
            print("Hinter dem Proxy erlaubte Netze:", *netconfig.proxy_regeln()[0])
        except ValueError as e:
            print(f"FEHLER: Alle Zugriffe sind gesperrt. {e}", file=sys.stderr)
    autosicherung.starten()
    paperless.starten()
    port = int(os.environ.get("FEE_AGENT_PORT", "8765"))
    cert, key = os.environ.get("FEE_TLS_CERT"), os.environ.get("FEE_TLS_KEY")
    if cert or key:
        # Unverschlüsselt nur auf diesem Rechner, im Netzwerk nur HTTPS
        import asyncio
        tls_port = int(os.environ.get("FEE_TLS_PORT", "8766"))
        print(f"Dieser Rechner: http://localhost:{port}  ·  Netzwerk: "
              f"https://{LAN['ip']}:{tls_port}")
        asyncio.run(_server_gemeinsam([
            uvicorn.Config(app, host="127.0.0.1", port=port, **proxy),
            uvicorn.Config(app, host=os.environ.get("FEE_BIND", "0.0.0.0"), port=tls_port,
                           ssl_certfile=cert or "", ssl_keyfile=key or "",
                           **proxy)]))
        return
    # Standard: alle Interfaces, Zugriff regelt die Middleware (Subnetz-Sperre).
    # FEE_BIND=127.0.0.1 beschränkt den Zugriff auf diesen Rechner.
    if not proxy["proxy_headers"]:
        print(f"GUI im Netzwerk: http://{LAN['ip']}:{port}  (Subnetz {LAN['subnetz']})")
    uvicorn.run(app, host=os.environ.get("FEE_BIND", "0.0.0.0"), port=port, **proxy)


if __name__ == "__main__":
    main()
