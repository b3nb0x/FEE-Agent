"""Oberfläche ohne Browser: Struktur und Sicherheitsregeln aus docs/ARCHITEKTUR.md."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "web"
JS = sorted((WEB / "static").rglob("*.js"))


@pytest.mark.parametrize("datei", sorted(WEB.glob("*.html")), ids=lambda p: p.name)
def test_html_ohne_inline_code_und_fremde_quellen(datei):
    html = datei.read_text(encoding="utf-8")
    assert not re.search(r"\son\w+\s*=|<style|\sstyle\s*=|javascript:|https?://", html, re.I)
    assert not re.search(r"<script(?![^>]*\ssrc=)", html, re.I)
    for ziel in re.findall(r'(?:src|href)="/static/([^"]+)"', html):
        assert (WEB / "static" / ziel).is_file(), ziel


@pytest.mark.parametrize("datei", JS, ids=lambda p: p.name)
def test_js_baut_nie_html_aus_text(datei):
    """h() erzeugt nur Textknoten; damit kann Fremdinhalt nie Code werden."""
    js = datei.read_text(encoding="utf-8")
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|"
                         r"new Function|srcdoc|DOMParser|localStorage|sessionStorage", js)
    assert not re.search(r"\bstyle\s*:(?!\s*'currency')|\.style\b|cssText", js)  # von der CSP gesperrt
    for ziel in re.findall(r"from '(\.[^']+)'", js):
        assert (datei.parent / ziel).resolve().is_file(), ziel


@pytest.mark.parametrize("datei", JS, ids=lambda p: p.name)
def test_js_importe_existieren(datei):
    """Jeder importierte Name muss im Zielmodul exportiert sein."""
    js = datei.read_text(encoding="utf-8")
    for namen, ziel in re.findall(r"import \{([^}]+)\} from '([^']+)'", js):
        quelle = (datei.parent / ziel).read_text(encoding="utf-8")
        exporte = set(re.findall(r"export (?:async )?(?:const|let|function) (\w+)", quelle))
        for name in (n.strip() for n in namen.split(",") if n.strip()):
            assert name in exporte, f"{name} fehlt in {ziel}"
            assert len(re.findall(rf"\b{name}\b", js)) > 1, f"{name} wird nicht benutzt"


@pytest.mark.skipif(not shutil.which("node"), reason="node fehlt")
@pytest.mark.parametrize("datei", JS, ids=lambda p: p.name)
def test_js_syntax(datei):
    subprocess.run(["node", "--input-type=module", "--check"], check=True,
                   input=datei.read_bytes(), capture_output=True)


def test_analyse_startet_nie_automatisch():
    """Nur der KI-Bereich darf Analysen starten, nie Upload, Start oder Seitenwechsel."""
    # dokumente.js liest dort nur den Stand der KI-Fristsuche, die ein eigener Knopf startet
    assert [p.name for p in JS if "'analysen'" in p.read_text(encoding="utf-8")] in (
        [], ["ki.js"], ["dokumente.js", "ki.js"])
    start = [p for p in JS if "'ki-fristen'" in p.read_text(encoding="utf-8")]
    assert [p.name for p in start] == ["dokumente.js"]
    text = start[0].read_text(encoding="utf-8")
    # Nur der Knopf im Menü „Mehr" einer Datei startet die Suche
    assert text.count("kiFristen(") == 2
    knopf_ = re.search(r"knopf\('Fristen mit KI suchen', async \(\) => \{\s*await kiFristen\(", text)
    assert knopf_ and text.rfind("menue(", 0, knopf_.start()) > text.rfind("});", 0, knopf_.start())


def test_dateien_ohne_endgueltiges_loeschen():
    """Ordner sind nur eine Zuordnung: Die Oberfläche löscht nie eine Datei."""
    js = (WEB / "static" / "js" / "seiten" / "fall" / "dokumente.js").read_text(encoding="utf-8")
    assert "'DELETE'" in js and js.count("'DELETE'") == 1 and "url('ordner', ordner.id), undefined, 'DELETE'" in js
    for pflicht in ("Datei auswählen", "Verschieben nach …", "In den Papierkorb", "Wiederherstellen",
                    "Noch keine Dateien. Ziehen Sie Dateien hierher"):
        assert pflicht in js
