"""Korrektur aus PR #14 in das installierte Plugin einbauen und prüfen.

Passt eine Stelle nicht genau einmal, stimmt das Ergebnis nicht oder nimmt das Plugin
eine DOCTYPE-Datei an, bricht der Bau ab. Das Abbild enthält kein Programm „patch“.
"""
import hashlib
import importlib.util
import re
import sys
from pathlib import Path

ERGEBNIS = {
    "detection.py": "1ac6fdb3f856c760c306c85ac92049b555ffcac43eb62fd5492c959d7128931c",
    "rendering.py": "f2b0f31d4fdb7c5f2ed40ad67982bdb5fbf9d5e38b95af935692ab2688c2d9bb"}

paket = Path(importlib.util.find_spec("paperless_ngx_erechnung").submodule_search_locations[0])
patch = Path(__file__).with_name("pr14-doctype.patch").read_text(encoding="utf-8")
for datei in re.split(r"^diff --git ", patch, flags=re.M)[1:]:
    name = re.search(r"^\+\+\+ b/src/paperless_ngx_erechnung/(\w+\.py)$", datei, re.M)[1]
    text = (paket / name).read_text(encoding="utf-8")
    for stelle in re.split(r"^@@ .*\n", datei, flags=re.M)[1:]:
        zeilen = stelle.splitlines(keepends=True)
        alt = "".join(z[1:] for z in zeilen if z[0] in " -")
        if text.count(alt) != 1:
            sys.exit(f"Die Korrektur passt nicht zu {name}")
        text = text.replace(alt, "".join(z[1:] for z in zeilen if z[0] in " +"))
    (paket / name).write_text(text, encoding="utf-8")
for name, summe in ERGEBNIS.items():
    if hashlib.sha256((paket / name).read_bytes()).hexdigest() != summe:
        sys.exit(f"{name} ist nach der Korrektur nicht wie erwartet")

from paperless_ngx_erechnung import detection, rendering  # noqa: E402 – erst nach der Korrektur

BOESE = b'<?xml version="1.0"?><!DOCTYPE x SYSTEM "http://127.0.0.1:9/x.dtd"><x/>'
for pruefung, fehler in ((detection.validate_german_erechnung_xml,
                          detection.ErechnungValidationError),
                         (rendering._select_normalizer, RuntimeError)):
    try:
        pruefung(BOESE)
    except fehler as e:
        if "DOCTYPE" in str(e):
            continue
    sys.exit("Das Plugin nimmt eine DOCTYPE-Datei an")
print("Korrektur eingebaut, DOCTYPE wird abgelehnt")
