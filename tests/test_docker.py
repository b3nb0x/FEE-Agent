"""Einrichtungsskript und Regeln, die ohne laufendes Docker prüfbar sind."""
import os
import shutil
import subprocess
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
