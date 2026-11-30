# Architektur

```
Browser (web/)  →  api/ (Schnittstellen)  →  Fachlogik  →  db.py  →  SQLite
                      ↑ schutz.py                        ↘ Fallordner
```

| Teil | Aufgabe |
|---|---|
| `server.py` | Nur Start (HTTP, HTTPS) |
| `app.py` | App zusammensetzen: Schutz, Schnittstellen, Oberfläche |
| `schutz.py` | Für jede Anfrage: Netz, Herkunft, Größe, Anmeldung, Header |
| `api/` | Je Themenbereich ein Modul. Prüft Rechte und Eingaben, rechnet nicht selbst |
| `api/gemeinsam.py` | Hilfen, die mehrere Schnittstellen brauchen |
| `analysen.py`, `agent.py` | KI-Analysen im Hintergrund, Aufrufe der Subagenten |
| `datenschutz.py` | Vorlage und Prüfregeln für den Hinweis am Anfrageformular |
| `fristen.py`, `rvg.py`, `xrechnung.py`, `ocr.py`, … | Fachlogik ohne Web-Bezug |
| `schema.py` | Tabellen und Migrationen, nur hinzufügend |
| `db.py` | Alle übrigen Datenbankzugriffe |
| `web/` | Oberfläche als ES-Module ohne Build-Schritt und ohne Inline-Code |

## Regeln
1. **Abhängigkeiten nur nach unten:** `api` → Fachlogik → `db`. Nie umgekehrt.
2. **Fälle** werden in `api/` nur über `gemeinsam.fall_ordner()` geöffnet, Originale nur
   über die Liste aus `gemeinsam.originale()`, nie über einen Pfad vom Browser.
3. **Datenbank:** Migrationen fügen nur hinzu, damit die vorige Version weiter startet.
   Neue Tabellen mit Falldaten gehören auch in `db.FALL_TABELLEN`, sonst bleiben beim
   Löschen Daten zurück (ein Test prüft das).
4. **Browser:** Elemente nur mit `h()` erzeugen, nie mit `innerHTML`. Jede Ansicht gehört
   zu genau einem Fall. Beim Verlassen werden ihre Anfragen abgebrochen.
5. **Protokoll:** Änderungen an Fristen, Dokumenten, Rechten, Rechnungen und Fällen
   protokollieren, aber keine Passwörter oder Schlüssel.
6. **KI-Endpoint:** nur über `netconfig.http_oeffnen()` aufrufen. In `run_workflow()` läuft
   jeder Modellaufruf über `fragen()`, das direkt davor `darf_senden()` prüft.
7. **`analysen.fall_sperre`:** halten, wenn eine Analyse startet, abgebrochen wird oder
   Falldaten schreibt, und beim Archivieren. Nie während eines Modellaufrufs. Wer auch
   `_nacheinander` braucht, nimmt es zuerst. Gilt nur innerhalb eines Serverprozesses.
8. **Einstellungen:** nur über feste Listen ausgeben (`get_settings`, `EXPORT_EINSTELLUNGEN`).
9. **`datenschutz.sperre`:** halten, wenn eine Online-Anfrage geprüft und angelegt, eine
   Fassung freigegeben oder das Formular ausgeschaltet wird. Schützt auch den Zähler je
   Gerät. Gilt nur innerhalb eines Serverprozesses; unveränderliche Fassungen und höchstens
   eine aktive sichert zusätzlich die Datenbank.
10. **Nutzer ändern:** laden und speichern immer unter `auth._lock` (nicht verschachteln).
11. **Ohne Anmeldung** erreichbar sind nur die Wege in `schutz.OFFEN` und `OFFENE_PFADE`
    (ein Test prüft die vollständige Liste).
12. **Neue Funktion:** Anforderung eintragen → Test schreiben → umsetzen → im Browser prüfen.
