"""Wem FEE-Agent die Geräteadresse glaubt, und welche Netze hinter dem Proxy gelten."""
import os
import subprocess
import sys
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

REPO = Path(__file__).resolve().parent.parent
CADDY, GATEWAY = "10.231.77.18", "10.231.77.1"
GEFAELSCHT = {"X-Forwarded-For": "192.168.1.20", "X-Forwarded-Proto": "https",
              "Forwarded": "for=192.168.1.20;proto=https"}


@pytest.fixture()
def proxy(test_env, monkeypatch):
    monkeypatch.setenv("FEE_PROXY_IP", CADDY)
    monkeypatch.setenv("FEE_GATEWAY_IP", GATEWAY)
    monkeypatch.setenv("FEE_TRUSTED_NETS", "192.168.1.0/24, 10.0.0.0/8")


def _uvicorn(absender):
    """Die App so, wie uvicorn sie mit den Einstellungen aus server.py startet."""
    from feeagent import server
    config = uvicorn.Config(server.app, **server._proxy())
    config.load()
    return TestClient(config.loaded_app, client=(absender, 5))


def _login(c, passwort="test", **kopf):
    return c.post("/api/login", json={"username": "kanzleichef", "password": passwort}, headers=kopf)


def _ips():
    from feeagent import auth
    return {w if isinstance(w, str) else w[0] for w in auth._fehlversuche}


@pytest.mark.parametrize("absender", ["127.0.0.1", "10.0.0.51"])
def test_ohne_proxy_zaehlt_nur_die_echte_adresse(test_env, monkeypatch, absender):
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "*")  # darf die Einstellung nicht aufweichen
    c = _uvicorn(absender)
    _login(c, "falsch", **GEFAELSCHT)
    assert _ips() == {absender}
    assert "secure" not in _login(c, **GEFAELSCHT).headers["set-cookie"].lower()


def test_caddy_wird_geglaubt(proxy):
    c = _uvicorn(CADDY)
    _login(c, "falsch", **GEFAELSCHT)
    assert _ips() == {"192.168.1.20"}
    assert "secure" in _login(c, **GEFAELSCHT).headers["set-cookie"].lower()


@pytest.mark.parametrize("absender", ["127.0.0.1", "10.231.77.19", "192.168.1.9"])
def test_andere_absender_werden_hinter_dem_proxy_nie_geglaubt(proxy, monkeypatch, absender):
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "*")
    c = _uvicorn(absender)
    assert _login(c, "falsch", **{**GEFAELSCHT, "X-Forwarded-For": "192.168.1.77"}) \
        .status_code in (401, 403)
    assert "192.168.1.77" not in _ips()


def test_sperre_gilt_hinter_dem_proxy_je_geraet(proxy):
    c = _uvicorn(CADDY)
    for _ in range(5):
        assert _login(c, "falsch", **GEFAELSCHT).status_code == 401
    assert _login(c, **GEFAELSCHT).status_code == 401
    assert _login(c, **{**GEFAELSCHT, "X-Forwarded-For": "192.168.1.21"}).status_code == 200


@pytest.mark.parametrize("ip,erlaubt", [
    ("192.168.1.20", True), ("10.9.9.9", True), ("10.0.0.2", True),
    (GATEWAY, False), (CADDY, False), ("127.0.0.1", False), ("::1", False),  # nie erlaubt
    ("192.168.2.20", False), ("172.17.0.1", False), ("::ffff:192.168.1.20", False),
    ("unsinn", False), ("", False)])
def test_hinter_dem_proxy_nur_gesetzte_netze(proxy, ip, erlaubt):
    from feeagent import netconfig
    assert netconfig.client_allowed(ip, "10.0.0.2") is erlaubt


@pytest.mark.parametrize("name,wert", [
    ("FEE_TRUSTED_NETS", "192.168.1.0/24, 0.0.0.0/0"), ("FEE_TRUSTED_NETS", "::/0"),
    ("FEE_TRUSTED_NETS", None), ("FEE_TRUSTED_NETS", ""), ("FEE_TRUSTED_NETS", " , "),
    ("FEE_TRUSTED_NETS", "192.168.1.0/24,kaputt"), ("FEE_TRUSTED_NETS", "192.168.1.20/24"),
    ("FEE_TRUSTED_NETS", "192.168.1.0/33"), ("FEE_GATEWAY_IP", ""), ("FEE_GATEWAY_IP", "x"),
    ("FEE_PROXY_IP", "")])
def test_fehler_sperren_alles(proxy, monkeypatch, name, wert):
    from feeagent import netconfig
    if wert is None:
        monkeypatch.delenv(name)
    else:
        monkeypatch.setenv(name, wert)
    with pytest.raises(ValueError, match=name):
        netconfig.proxy_regeln()
    for ip in ("192.168.1.20", "127.0.0.1", "10.0.0.2"):
        assert not netconfig.client_allowed(ip, "10.0.0.2")


def test_einzelne_adresse_meint_hinter_dem_proxy_nur_dieses_geraet(proxy, monkeypatch):
    from feeagent import netconfig
    monkeypatch.setenv("FEE_TRUSTED_NETS", "192.168.1.20")
    assert netconfig.client_allowed("192.168.1.20", "")
    assert not netconfig.client_allowed("192.168.1.21", "")


@pytest.mark.parametrize("wert", ["", "*", "10.231.77.0/28", "caddy", "10.0.0.1,10.0.0.2"])
def test_start_bricht_ohne_genaue_proxy_adresse_ab(tmp_path, wert):
    env = {**os.environ, "FEE_DB_PATH": str(tmp_path / "f.db"), "FEE_PROXY_IP": wert,
           "FEE_MANDATE_DIR": str(tmp_path / "m")}
    r = subprocess.run([sys.executable, "-m", "feeagent.server"], cwd=REPO, env=env,
                       capture_output=True, text=True, timeout=20)
    assert r.returncode != 0 and "FEE_PROXY_IP" in r.stderr and "Traceback" not in r.stderr


@pytest.mark.parametrize("proxy_ip", [None, CADDY])
@pytest.mark.parametrize("tls", [False, True])
def test_jeder_start_setzt_das_vertrauen_und_meldet_fehler(
        test_env, monkeypatch, capsys, proxy_ip, tls):
    from feeagent import autosicherung, paperless, server
    starts = []

    async def nichts(_):
        pass
    monkeypatch.setattr(autosicherung, "starten", lambda: None)
    monkeypatch.setattr(paperless, "starten", lambda: None)
    monkeypatch.setattr(server, "_server_gemeinsam", nichts)
    monkeypatch.setattr(uvicorn, "run", lambda app, **k: starts.append(k))
    monkeypatch.setattr(uvicorn, "Config", lambda app, **k: starts.append(k))
    if tls:
        monkeypatch.setenv("FEE_TLS_CERT", "x")
    if proxy_ip:
        monkeypatch.setenv("FEE_PROXY_IP", proxy_ip)
    server.main()
    assert len(starts) == (2 if tls else 1)
    assert all(k["proxy_headers"] is bool(proxy_ip) for k in starts)
    assert all(k["forwarded_allow_ips"] == (proxy_ip or []) for k in starts)
    assert ("Alle Zugriffe sind gesperrt" in capsys.readouterr().err) is bool(proxy_ip)
