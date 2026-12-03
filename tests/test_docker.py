"""Einrichtungsskript und Regeln, die ohne laufendes Docker prüfbar sind."""
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


@pytest.mark.skipif(os.getuid() != 1000, reason="einrichten.sh verlangt Benutzer 1000 oder root")
def test_einrichten_legt_geheimnisse_sicher_an_und_ueberschreibt_nie(tmp_path):
    (tmp_path / "docker").mkdir()
    shutil.copy(REPO / "docker/einrichten.sh", tmp_path / "docker")
    shutil.copy(REPO / ".env.example", tmp_path)

    def einrichten():
        r = subprocess.run(["sh", "docker/einrichten.sh"], cwd=tmp_path,
                           capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    ordner = tmp_path / "geheimnisse"
    rc, ausgabe = einrichten()
    dateien = [ordner / "paperless" / n for n in ("schluessel", "admin-passwort")]
    werte = [d.read_text() for d in dateien]
    assert rc == 0 and len(set(werte)) == 2
    for datei, wert in zip(dateien, werte):
        assert len(wert) == 64 and wert not in ausgabe
        assert datei.stat().st_mode & 0o777 == 0o600
    for o in (ordner, ordner / "paperless", ordner / "fee-agent"):
        assert o.stat().st_mode & 0o777 == 0o700
    (tmp_path / ".env").write_text("FEE_ADRESSE=eigen")
    rc, ausgabe = einrichten()
    assert rc == 0 and [d.read_text() for d in dateien] == werte
    assert not any(w in ausgabe for w in werte)
    assert (tmp_path / ".env").read_text() == "FEE_ADRESSE=eigen"
    dateien[0].write_text("")  # nach einem Abbruch, z. B. bei voller Festplatte
    assert einrichten()[0] != 0 and dateien[0].read_text() == ""


def test_geheimnisse_nie_im_repo_oder_abbild():
    ignoriert = (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in ignoriert and "geheimnisse/" in ignoriert
    regeln = [z for z in (REPO / ".dockerignore").read_text(encoding="utf-8").splitlines()
              if z and not z.startswith("#")]
    assert regeln[0] == "*" and all(z.startswith("!") for z in regeln[1:])
    assert not any("env" in z or "geheimnisse" in z for z in regeln)


def test_nur_caddy_hat_ports_und_duplikate_bleiben_erlaubt():
    zeilen = (REPO / "docker-compose.yml").read_text(encoding="utf-8").splitlines()
    dienst, mit_ports = "", []
    for z in zeilen:
        if z.startswith("  ") and z[2] != " " and z.rstrip().endswith(":"):
            dienst = z.strip(" :")
        elif z.strip().startswith("ports:"):
            mit_ports.append(dienst)
        assert "docker.sock" not in z
        assert "DELETE_DUPLICATES" not in z or z.strip().startswith("#")
    assert mit_ports == ["caddy"]


def test_test_pakete_nicht_im_abbild():
    zeilen = [z for z in (REPO / "docker/anforderungen.txt").read_text(encoding="utf-8")
              .splitlines() if not z.startswith("#")]
    assert zeilen and all("==" in z for z in zeilen)
    assert not any(z.startswith(("pytest", "httpx")) for z in zeilen)


def test_docker_dateien_nicht_von_git_ignoriert():
    """Sonst fehlt einer neuen Installation z. B. die Korrektur des Plugins."""
    if not (REPO / ".git").exists():
        pytest.skip("kein Git-Verzeichnis")
    dateien = [str(d.relative_to(REPO)) for d in (REPO / "docker").rglob("*") if d.is_file()]
    assert "docker/paperless/pr14-doctype.patch" in dateien
    r = subprocess.run(["git", "check-ignore", "--no-index", *dateien], cwd=REPO,
                       capture_output=True, text=True)
    assert (r.returncode, r.stdout) == (1, ""), r.stdout + r.stderr


def _block(text: str, kopf: str) -> str:
    """Abschnitt ab der Zeile kopf bis zur nächsten Zeile mit gleicher oder kleinerer Einrückung."""
    zeilen = text.splitlines()
    i = zeilen.index(kopf)
    tiefe = len(kopf) - len(kopf.lstrip())
    rest = []
    for z in zeilen[i + 1:]:
        if z.strip() and not z.lstrip().startswith("#") and len(z) - len(z.lstrip()) <= tiefe:
            break
        rest.append(z)
    return "\n".join(rest)


def test_lokale_ki_abgeschottet_und_nur_im_profil():
    text = (REPO / "docker-compose.yml").read_text(encoding="utf-8")
    ki = _block(text, "  ki:")
    assert "<<: *schutz" in ki and "profiles: [ki-lokal]" in ki  # read_only, cap_drop, no-new-privileges
    assert "ports" not in ki and "expose" not in ki
    assert 'user: "65534:65534"' in ki and "ki-modelle:/modelle:ro" in ki
    assert "image: ghcr.io/ggml-org/llama.cpp:server@sha256:" in ki
    assert "mem_limit: ${FEE_KI_SPEICHER:-" in ki and "cpus: ${FEE_KI_CPUS:-" in ki
    assert "healthcheck:" in ki and "--n-predict" in ki and "--no-webui" in ki
    # Nur ein Netz, ohne Internet, und dort nur FEE-Agent
    assert _block(ki, "    networks:").split() == ["ki-lokal:", "ipv4_address:",
                                                     "${FEE_DOCKER_PRAEFIX:-10.231.77}.34"]
    netz = _block(_block(text, "networks:"), "  ki-lokal:")
    assert "<<: *intern" in netz and ".32/28" in netz
    assert "internal: true" in _block(text, "x-intern: &intern")
    assert text.count("ki-lokal:") == 3  # Dienst ki, FEE-Agent, Netz
    agent = _block(text, "  fee-agent:")
    assert "FEE_KI_LOKAL_URL: http://${FEE_DOCKER_PRAEFIX:-10.231.77}.34:8080/v1" in agent
    assert "ipv4_address: ${FEE_DOCKER_PRAEFIX:-10.231.77}.35" in agent


def test_ki_modell_nicht_in_der_gesamtsicherung():
    from feeagent import gesamtsicherung
    assert not any("ki" in v for v in gesamtsicherung.TEILE)
    assert "ki-modelle" not in (REPO / "docker/sichern.sh").read_text(encoding="utf-8")
    assert "ki-modelle:" in _block((REPO / "docker-compose.yml").read_text(encoding="utf-8"),
                                   "volumes:")


def test_ki_modell_skript_prueft_feste_datei():
    import re
    skript = (REPO / "docker/ki-modell.sh").read_text(encoding="utf-8")
    werte = dict(re.findall(r"^([A-Z0-9]+)=(\S+)$", skript, re.M))
    assert re.fullmatch(r"[0-9a-f]{64}", werte["SHA256"])
    assert re.fullmatch(r"[0-9a-f]{40}", werte["REVISION"])  # fester Commit, kein „main“
    assert werte["QUELLE"].startswith("https://huggingface.co/")
    assert '"$QUELLE/resolve/$REVISION/$DATEI"' in skript and "sha256sum -c" in skript
    assert "Apache-2.0" in skript and os.access(REPO / "docker/ki-modell.sh", os.X_OK)
    # Erst nach der Prüfung unter dem Namen des Modells, nie über eine vorhandene Datei
    assert skript.index("pruefen \".teil-") < skript.index('mv -n ".teil-')
    datei = werte["DATEI"]
    assert f"#FEE_KI_MODELL={datei}" in (REPO / ".env.example").read_text(encoding="utf-8")
    assert (REPO / "docker-compose.yml").read_text(encoding="utf-8").count(
        f"${{FEE_KI_MODELL:-{datei}}}") == 3


def test_lokale_ki_gilt_als_lokal_und_erscheint_in_status_und_einstellungen(client, monkeypatch):
    from feeagent import freigabe, netconfig
    url = "http://10.231.77.34:8080/v1"
    assert not netconfig.endpoint_extern(url) and netconfig.endpoint_fehler(url, lokal=True) == ""
    assert freigabe.fehler({"art": "lokal", "endpoint": url, "model": "m", "api_key": ""}) == ""
    assert client.get("/api/status").json()["ki_lokal"] is None
    assert "ki_im_geraet" not in client.get("/api/settings").json()
    with socket.create_server(("127.0.0.1", 0)) as s:  # nimmt an, antwortet nie
        monkeypatch.setenv("FEE_KI_LOKAL_URL", f"http://127.0.0.1:{s.getsockname()[1]}/v1")
        monkeypatch.setenv("FEE_KI_LOKAL_MODELL", "modell.gguf")
        beginn = time.monotonic()
        ki = client.get("/api/status").json()["ki_lokal"]
        assert ki["erreichbar"] is False and ki["modell"] == "modell.gguf"
        assert time.monotonic() - beginn < 5
    assert client.get("/api/settings").json()["ki_im_geraet"]["model"] == "modell.gguf"


def test_lokale_ki_erreichbar_ueber_health(client, monkeypatch):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Health(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == "/health" else 404)
            self.end_headers()

        def log_message(self, *a):
            pass

    with HTTPServer(("127.0.0.1", 0), Health) as srv:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        monkeypatch.setenv("FEE_KI_LOKAL_URL", f"http://127.0.0.1:{srv.server_port}/v1")
        assert client.get("/api/status").json()["ki_lokal"]["erreichbar"] is True
        srv.shutdown()


def test_lokale_ki_bekommt_mehr_zeit(monkeypatch):
    from feeagent import agent
    zeiten = []
    monkeypatch.setattr(agent, "llm_chat", lambda *a, timeout, **k: zeiten.append(timeout) or "ok")
    for url in ("http://10.231.77.34:8080/v1", "https://api.example.com/v1"):
        agent.run_workflow("Frage", "", {"endpoint": url, "model": "m"}, darf_senden=lambda: True)
    assert set(zeiten[:5]) == {1800} and set(zeiten[5:]) == {600}


def test_zeitzone_und_grenzen_fuer_fee_agent():
    """Ohne Zeitzone gälte UTC: Rechnungsdatum und „heute fällig“ kippten zu spät."""
    bau = (REPO / "Dockerfile").read_text(encoding="utf-8")
    assert "TZ=Europe/Berlin" in bau and " tzdata " in bau
    agent = _block((REPO / "docker-compose.yml").read_text(encoding="utf-8"), "  fee-agent:")
    assert "TZ: ${FEE_ZEITZONE:-Europe/Berlin}" in agent
    for grenze in ("mem_limit: ${FEE_SPEICHER:-", "pids_limit: ${FEE_PROZESSE:-", "cpus: ${FEE_CPUS:-"):
        assert grenze in agent


def test_hsts_nur_im_https_block():
    caddy = (REPO / "docker/caddy/Caddyfile").read_text(encoding="utf-8")
    kopf = 'header Strict-Transport-Security "max-age=86400"'
    assert caddy.count(kopf) == 1 and caddy.index(kopf) > caddy.index("https://{$FEE_ADRESSE} {")
