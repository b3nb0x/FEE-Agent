# Zwischenstand Neuaufbau (30.11.2026) – NICHT einspielen
Letzter Testlauf: 117 bestanden, 65 fehlgeschlagen (RecursionError). Als Nächstes:
1. `api/gemeinsam.py`: `fall_ordner()` ruft sich selbst auf. Muss `agent.mandate_path(slug)` prüfen (404).
2. `api/dokumente.py`: beim Paperless-Umbau fielen `dokumente_liste`, `dokument_laden`, `dokument_text`
   weg. Aus `git show 40f55bf:feeagent/server.py` übernehmen (Namen aus `gemeinsam` nutzen).
3. Gezielt testen, dann einmal alles. Routen gegen 40f55bf vergleichen (gewollt: `chat` → `analysen`).
4. Oberfläche neu: `web/static/` (ES-Module, `h()`, Hash-Adressen), `anfrage.html` (Platzhalter).
   Die alte `index.html` läuft mit der strengen CSP nicht. `test_gui.py` anpassen.
5. Browsertest mit Playwright/Firefox auf getrenntem Testserver, README anpassen.
Danach diese Datei löschen. Live und GitHub: 340a3e3. Fallstruktur (alte Oberfläche): 40f55bf.
