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
| `auth.py`, `konto.py` | Passwörter, Anmeldung und Sitzungen; Befehl für Admins auf dem Server |
| `api/` | Je Themenbereich ein Modul. Prüft Rechte und Eingaben, rechnet nicht selbst |
| `api/gemeinsam.py` | Hilfen, die mehrere Schnittstellen brauchen |
| `analysen.py`, `agent.py` | KI-Analysen im Hintergrund, Aufrufe der Subagenten |
| `freigabe.py` | Regeln für KI-Ziele und Cloud-Freigaben. Rechnet nur, ohne Datenbankzugriff |
| `sicherung.py` | Sicherungen bauen und prüfen, von Hand und per `--pruefen` (ohne FastAPI) |
| `gesamtsicherung.py` | Archiv der ganzen Docker-Installation schreiben, prüfen und zurückspielen, läuft in Hilfscontainern. FEE-Agent selbst liest daraus nur den Zeitpunkt der letzten Sicherung |
| `gesundheit.py` | Funktionsprüfung für Docker: Server und Datenbank, nur lesend |
| `autosicherung.py`, `schluessel.py`, `sicherungsziel.py` | Zeitplan und Aufbewahrung, öffentlicher GnuPG-Schlüssel, Zugriff auf das NAS |
| `unterschrift.py` | Codes, Begrenzung der Versuche und Bildprüfung für Unterschriften |
| `paperless.py` | Kopien an Paperless übergeben, prüfen, suchen und löschen; die Zustände stehen oben in der Datei |
| `xmlpruefung.py` | XML ohne DTD lesen und entscheiden, was nie an Paperless darf. Rechnet nur |
| `kosit.py` | E-Rechnungen mit dem KoSIT-Validator prüfen (Java-Unterprozess, ohne Datenbank) |
| `datenschutz.py` | Vorlage und Prüfregeln für den Hinweis am Anfrageformular |
| `fristen.py`, `rvg.py`, `xrechnung.py`, `ocr.py`, … | Fachlogik ohne Web-Bezug |
| `schema.py` | Tabellen und Migrationen, nur hinzufügend |
| `db.py` | Alle übrigen Datenbankzugriffe |
| `web/` | Oberfläche als ES-Module ohne Build-Schritt und ohne Inline-Code |

## Regeln
1. **Abhängigkeiten nur nach unten:** `api` → Fachlogik → `db`. Nie umgekehrt. Ausnahme:
   Module, die nur rechnen (`freigabe.py`, `xrechnung.py`), darf `db` in Transaktionen nutzen.
2. **Fälle** werden in `api/` nur über `gemeinsam.fall_ordner()` geöffnet, Originale nur
   über die Liste aus `gemeinsam.originale()`, nie über einen Pfad vom Browser.
   Ordner je Fall (`ordner`, `datei_ordner`) sind nur eine Zuordnung in der Datenbank: Die
   Originale bleiben flach in `eingang/`, ihr Name bleibt überall der Schlüssel. Ohne Zuordnung
   liegt eine Datei im Eingang. Endgültiges Löschen von Dateien gibt es nicht (Papierkorb).
3. **Datenbank:** Migrationen fügen nur hinzu, damit die vorige Version weiter startet.
   Neue Tabellen mit Falldaten gehören auch in `db.FALL_TABELLEN`, sonst bleiben beim
   Löschen Daten zurück (ein Test prüft das).
4. **Browser:** Elemente nur mit `h()` erzeugen, nie mit `innerHTML`. Jede Ansicht gehört
   zu genau einem Fall. Beim Verlassen werden ihre Anfragen abgebrochen.
5. **Protokoll:** Änderungen an Fristen, Dokumenten, Rechten, Rechnungen und Fällen
   protokollieren, aber keine Passwörter oder Schlüssel.
6. **KI-Endpoint:** nur über `netconfig.http_oeffnen()` aufrufen. In `run_workflow()` läuft
   jeder Modellaufruf über `fragen()`, das direkt davor `darf_senden()` prüft (Pflichtangabe). Start und
   Prüfung laufen über `db._ki_pruefen()`, jeweils in einer Transaktion.
7. **`analysen.fall_sperre`:** halten, wenn eine Analyse startet, abgebrochen wird oder
   Falldaten schreibt, beim Anlegen von Fällen über die Verwaltung, beim Archivieren und
   Wiederherstellen, bei Cloud-Freigaben und beim Speichern der KI-Einstellungen. Nie während
   eines Modellaufrufs. Reihenfolge: `_nacheinander` → `fall_sperre` → Datenbank-Transaktion.
   Gilt nur innerhalb eines Serverprozesses; Freigabe, Start und Widerruf sichert zusätzlich
   die Transaktion. Nie zusammen mit `auth._lock` oder `datenschutz.sperre` halten.
8. **Einstellungen:** nur über feste Listen ausgeben (`get_settings`, `EXPORT_EINSTELLUNGEN`).
9. **`datenschutz.sperre`:** halten, wenn eine Online-Anfrage geprüft und angelegt, eine
   Fassung freigegeben oder das Formular ausgeschaltet wird. Schützt auch den Zähler je
   Gerät. Gilt nur innerhalb eines Serverprozesses; unveränderliche Fassungen und höchstens
   eine aktive sichert zusätzlich die Datenbank.
10. **Nutzer und Passwörter ändern:** prüfen und speichern immer in **einer** Transaktion in
    `db.py`, denn `feeagent.konto` läuft in einem eigenen Prozess. `users` nie leeren und neu
    schreiben: Der Trigger `nutzer_geloescht` löscht dann die Passwörter. Keine Spalten an
    `users` anhängen, sonst kann die vorige Version nicht mehr speichern. Jede Sitzung ist an
    den Hash gebunden, mit dem sie geprüft wurde, und `auth.session()` vergleicht ihn jedes
    Mal. Hashes nie ausgeben oder exportieren. scrypt nur über `auth._scrypt()` (Begrenzung).
11. **Ohne Anmeldung** erreichbar sind nur die Wege in `schutz.OFFEN` und `OFFENE_PFADE`
    (ein Test prüft die vollständige Liste). Mit Startpasswort geht nur
    `schutz.MIT_STARTPASSWORT` (ein Test prüft alle anderen Wege). 422-Antworten
    enthalten nie die Eingaben.
12. **Sicherungen:** `sicherung.sperre` schützt nur lokale Arbeit (Bauen, Prüfen,
    Verschlüsseln) und das endgültige Löschen. Web-Anfragen warten nie darauf (409).
    `autosicherung.lauf_sperre` schützt den ganzen automatischen Lauf und das Einrichten des
    Ziels. Reihenfolge: `lauf_sperre` → `sicherung.sperre` → Datenbank-Transaktion. Beim
    Arbeiten nie `fall_sperre` oder eine Transaktion halten. Alles gilt nur in einem
    Serverprozess.
13. **Sicherungsziel:** nur über `sicherungsziel.ziel_oeffnen()` und nur im Hintergrund, nie in
    einer Web-Anfrage. Der Zeitplan startet nur in `server.main()`.
14. **Fehler bei Sicherungen:** nur über `sicherung.meldung()` ausgeben. Der Text eines
    `OSError` enthält Pfade und damit Fallnamen. Die Tabelle `sicherungen` steht nicht im
    Export: Sie enthält Ziel- und Schlüsselangaben, aber keine Kanzleidaten.
15. **Unterschriften:** nie mit `ki_freigaben` verbinden. Codes nur als Hash speichern und nur im
    POST-Body übertragen. Speichern, beenden und archivieren unter `fall_sperre`; Code und
    Unterschrift in einer Transaktion. Bilder nur über `bild_pruefen()` übernehmen, das sie aus
    den Bildpunkten neu aufbaut.
16. **Neue Tabellen mit Falldaten** auch in den Trigger `fall_geloescht` und in
    `altdaten_entfernen()` aufnehmen: Ältere Versionen löschen sie nicht mit.
17. **Geräteadresse:** Jeder Start in `server.py` nutzt `_proxy()`, denn uvicorn glaubt sonst
    jedem lokalen Programm. `FEE_PROXY_IP` ist genau eine Adresse. Ist sie gesetzt, gelten nur die
    Regeln aus `netconfig.proxy_regeln()`, und jeder Fehler darin sperrt alles.
18. **Paperless:** jede Anfrage über `paperless._anfrage()` (feste Adresse, kein Proxy, keine
    Umleitung, Grenzen für Zeit und Größe), außer der Suche und dem Verbindungstest nur im
    Hintergrund und nie unter `fall_sperre`. Antworten sind nicht vertrauenswürdig: Typen prüfen,
    Texte nur über `_kurz()`. Der Hintergrund startet nur in `server.main()`.
19. **Nie doppelt übergeben:** `db.uebergabe_senden()` speichert „gesendet" **vor** dem Senden.
    Davor wird immer gesucht, zuerst nach Aufgaben, dann nach Dokumenten und im Papierkorb.
    Zurück auf „wartet" geht es nur, wenn sicher nichts ankam. Die Datei wird einmal gelesen, und
    genau dieser Inhalt wird geprüft und gesendet.
20. **Löschaufträge für Paperless** erzeugt nur der Auslöser `paperless_fall_geloescht`, damit er
    auch bei älteren Versionen greift, und das erneute Übergeben von Hand (für die alte
    FEE-ID). `uebergaben` steht deshalb in `FALL_TABELLEN` hinter `mandate_meta`. Aufträge
    enthalten keine Namen und bleiben auch erledigt stehen. Vor jedem Löschen müssen Besitzer und
    Titel stimmen. `zugang` bindet jede Zeile an genau ein Paperless.
21. **Rechnungen an die Kanzlei** liegen in `_archiv/kanzlei-rechnungen`
    (`agent.kanzlei_ordner()`). Dort sichern sie auch ältere Versionen mit, können sie aber nicht
    als Fall öffnen. Nicht verschieben. Nie in Suche, Fristen oder KI aufnehmen.
22. **Gesamtsicherung:** Nur die Host-Skripte steuern Docker, FEE-Agent nie. `sichern.sh` fasst das
    NAS im Stillstand nicht an und startet immer genau die vorher laufenden Container
    (nach ID, ohne sie neu zu erstellen). Ob Paperless fertig ist, entscheiden Valkey und
    Worker in der Reihenfolge Warteschlange → reserviert → in Arbeit, nie die Paperless-Datenbank.
    Danach prüft `sichern.sh` den stehenden Valkey-Bestand noch einmal.
23. **Wiederherstellen:** Das Archiv ist nicht vertrauenswürdig und wird zweimal vollständig geprüft.
    Alles wird ohne `tarfile.extract()` angelegt, nur Dateien und Ordner. Die Volumes gehören root
    (0700), bis `freigeben()` als letzter Schritt läuft. `sicherung.anhalten()` gilt für
    jede Kopie und jede wiederhergestellte FEE-Datenbank. Was neu von selbst läuft, muss
    dort und in `docker-compose.probe.yml` aus sein. `.env` nie übernehmen, nur daneben legen.
24. **Statusseite:** nur Zahlen, Zeiten und Fehlertexte ohne Namen. Sie hält keine Sperre, ändert
    nichts und berührt nie das NAS. Paperless fragt sie nur über `paperless.erreichbar()`
    (3 Sekunden, höchstens zwei gleichzeitig). `gesamtsicherung.json` ist nie in einem Archiv und
    darf nie daraus wiederhergestellt werden.
25. **KoSIT-Prüfung:** Java läuft als Unterprozess mit eigenem Temp-Ordner, höchstens 60 Sekunden,
    256 MB Heap und nie zwei Läufe gleichzeitig. Vorher sperrt `xmlpruefung.text()` DOCTYPE und
    Entities, auch im Bericht. Das Ergebnis kommt nur aus dem Bericht (nie aus der Konsole),
    ohne `documentData`, Meldungen gekürzt. Bei eigenen Rechnungen gilt ein Ergebnis nur für
    die Datei mit genau dieser SHA-256: Erzeugt eine neue Version andere Bytes, wird beim
    Herunterladen neu geprüft. Gespeichert wird nur das erste endgültige Ergebnis, der Auslöser
    `rechnung_kosit_unveraenderlich` verhindert jede spätere Änderung.
26. **Neue Funktion:** Anforderung eintragen → Test schreiben → umsetzen → im Browser prüfen.

## Docker

Anleitung: [INSTALLATION.md](INSTALLATION.md).

| Netz | Teilnehmer | Nach außen |
|---|---|---|
| `aussen` | Caddy | Ports im Kanzleinetz, nur IPv4. Kein Internet, weil Docker die Absender nicht umschreibt (kein Masquerading). Namensauflösung und Dienste auf dem Server bleiben erreichbar |
| `front` | Caddy, FEE-Agent | nein |
| `archiv` | FEE-Agent, Paperless | nein |
| `warteschlange` | Paperless, Valkey | nein |
| `ki-lokal` | FEE-Agent (`.35`), KI (`.34`, nur mit Profil `ki-lokal`) | nein |
| `ki` (nur mit `docker-compose.ki.yml`) | FEE-Agent | ja, unbeschränkt |

- **Interne Netze** sind `internal` und `isolated`: Auch der Server selbst hat dort keine
  IP-Adresse. Innerhalb eines Netzes erreichen sich die Teilnehmer in beide Richtungen.
- **Feste Adressen** in `front`: FEE-Agent glaubt genau der Adresse von Caddy und lauscht
  nur auf seiner eigenen Adresse dort. Paperless kommt deshalb nicht an FEE-Agent heran. Das
  Docker-Gateway von `aussen` ist immer gesperrt (`FEE_GATEWAY_IP`).
- **Ohne Compose** startet das Abbild nicht, denn `FEE_PROXY_IP` ist darin leer. Sonst ginge die
  Anmeldung unverschlüsselt durchs Netz.
- **Lokale KI** (Dienst `ki`, llama.cpp, Abbild per Prüfsumme): gilt durch ihre feste private
  Adresse als lokal (`FEE_KI_LOKAL_URL`, auch die Vorgabe für neue Installationen). Modell nur
  lesend aus dem Volume `ki-modelle`, das nicht zur Gesamtsicherung gehört. Speicher und CPU
  begrenzt, eine Anfrage nach der anderen, Antwortlänge begrenzt. Lokale Schritte dürfen
  30 Minuten dauern statt 10.
- **Rechte:** Alle Dienste laufen ohne root (Valkey als 999, KI als 65534, sonst 1000), ohne Capabilities, mit
  `no-new-privileges` und schreibgeschützt. Sie schreiben nur in ihre Volumes und in tmpfs. Neue
  Volumes übernehmen die Rechte aus dem Abbild. Der Docker-Socket ist nirgends eingebunden.
- **Geheimnisse:** `docker/einrichten.sh` legt sie mit Rechten 0600 an, nie im Abbild oder in
  `.env`. Paperless bekommt sie als Dateien. Beim Start legt es sie auch im Arbeitsspeicher ab
  (tmpfs `/run`) und übergibt sie seinen Prozessen als Umgebungsvariablen. Wer auf dem Server
  root ist oder Docker steuern darf, kann sie lesen. `docker/paperless-verbinden.sh` legt den
  Zugang eines eingeschränkten Paperless-Nutzers in `geheimnisse/fee-agent/` ab. Nur diesen
  Ordner sieht FEE-Agent (schreibgeschützt), nie das Admin-Passwort von Paperless.
- **Hilfscontainer** für Sicherung und Wiederherstellung nutzen nur vorhandene Abbilder, ohne
  Netz (`--network none`), schreibgeschützt, ohne Docker-Protokoll und mit `no-new-privileges`:

  | Schritt | Benutzer | Rechte | Warum |
  |---|---|---|---|
  | Sichern: Größe, Archiv, Schlüssel ohne laufenden FEE-Agent | root | `DAC_READ_SEARCH` | Liest Dateien von 1000, 999 und root. Darf mit diesem Recht nichts schreiben. Alle Daten sind nur lesend eingehängt |
  | Valkey-Bestand prüfen | 999 | keine | Eigener Prozess ohne Netz, Volume nur lesend |
  | Ziel prüfen, Datei ablegen | 1000 | keine | Nur der Zielordner ist beschreibbar, wie bei der Automatik |
  | Archiv prüfen | 1000 | keine | Archiv über die Eingabe, beschreibbar ist nur der Arbeitsordner |
  | Entpacken und freigeben | root | `CHOWN` | Stellt die Eigentümer wieder her, nur neue Volumes sind eingehängt. Rechte werden vor dem Eigentümer gesetzt, deshalb reicht das |

- **KoSIT-Validator** (Apache-2.0) und seine Konfiguration lädt der Bau nur mit fester
  SHA-256 nach `/opt/kosit` (root, nur lesbar). Java (`openjdk-21-jre-headless`) kommt aus
  Debian. Zur Laufzeit gibt es kein Netz, der Validator schreibt nur in `/tmp`.
- **Paperless** hat keinen gemeinsamen Ordner mit FEE-Agent. Der Plugin-Ordner
  `docker/paperless/` steht wegen der GPL für sich.
