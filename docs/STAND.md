# Zwischenstand Neuaufbau – NICHT einspielen
Live und GitHub: 340a3e3. Fallstruktur mit alter Oberfläche: 40f55bf.

- [x] **1 Server:** repariert. 181 Tests bestanden, 1 erwartet offen (`test_seiten_ohne_inline_code`:
  alte `index.html` hat noch Inline-Code; wird mit Etappe 2 grün, nicht abschwächen).
  Routen wie 40f55bf, gewollt: `chat` → `analysen` (4 Routen), neu `/anfrage`.
- [ ] **2 Oberfläche:** Grundgerüst, Anmeldung, Fallübersicht. `web/index.html` neu (ohne Inline-Code),
  `web/static/` mit ES-Modulen, `h()`, Hash-Adressen. `app.css` ist noch leer. Anfragen beim
  Verlassen einer Ansicht abbrechen. `test_gui.py` auf die neue Struktur umstellen
  (Aussagen erhalten, u. a. keine automatische Analyse als Standard).
- [ ] **3 Fall:** Übersicht, Dokumente, Fristen
- [ ] **4 Fall:** KI, Schriftverkehr, Abrechnung, Protokoll
- [ ] **5** Verwaltung, Suche, Werkzeuge, `anfrage.html` (Platzhalter)
- [ ] **6** Browsertest (Firefox, getrennter Testserver), README, Gesamttest; danach diese Datei löschen
