"""GUI ohne Browser: verwendete IDs und Funktionen müssen existieren."""
import re
from collections import Counter
from pathlib import Path

HTML = (Path(__file__).resolve().parent.parent / "web" / "index.html").read_text(encoding="utf-8")


def test_ids_vorhanden_und_eindeutig():
    ids = Counter(re.findall(r'\bid="([\w-]+)"', HTML))
    assert [i for i, n in ids.items() if n > 1] == []
    assert set(re.findall(r"\$\('([\w-]+)'\)(?!\s*\+)", HTML)) - set(ids) == set()


def test_handler_vorhanden():
    funktionen = set(re.findall(r"function (\w+)\(", HTML))
    handler = " ".join(re.findall(r'\bon\w+="([^"]*)"', HTML))
    aufrufe = set(re.findall(r"(?<![\w.$])([a-z]\w+)\(", handler)) - {"if"}
    assert aufrufe and aufrufe - funktionen == set()


def test_analyse_startet_nicht_automatisch():
    assert re.search(r'id="a-auto"(?![^>]*checked)', HTML)
