# FEE-Agent – Der eigenständige juristische Master-Agent

<p align="center">
  <img src="assets/banner.jpg" alt="FEE-Agent – Juristischer Master-Agent" width="720">
</p>

**FEE-Agent** ist ein eigenständiges Programm (kein Hermes, kein Claude Code nötig): Ein Master-Agent orchestriert spezialisierte Subagenten für die juristische Fallbearbeitung – **Analyse, Planung, Recherche, Prüfung, rechtliche Darstellung** – und die Web-GUI verwaltet Mandate, Dokumente und Fristen. Die Wissensbasis (Recherche-Abläufe, Instincts, Security-Regeln) kommt aus dem [F.E.E.-Repo](https://github.com/b3nb0x/F.E.E.).

## Architektur

<p align="center">
  <img src="assets/architektur.svg" alt="FEE-Agent Architektur: Web-GUI, FastAPI-Server, Master-Agent mit 6-Phasen-Workflow, Subagenten, LLM-Endpoint" width="840">
</p>

**Der 6-Phasen-Workflow** (siehe `WORKFLOW.md`):

1. **Aufnahme** (Master) – Anliegen + Mandat klären
2. **Analyse** (Subagent `analyse`) – Sachverhalt strukturieren, Lücken finden
3. **Planung** (Subagent `planung`) – Prüfreihenfolge, Fristen ⚠️, Rechtsweg
4. **Recherche + Prüfung** (Subagents `recherche` + `pruefung`) – Fundstellen verifizieren, Gutachtenstil
5. **Darstellung** (Subagent `darstellung`) – Bericht mit Handlungsempfehlungen
6. **Abschluss** (Master) – Ergebnis mit Pflicht-Haftungshinweis

Jede Ausarbeitung endet wörtlich mit dem Haftungshinweis (keine Rechtsberatung im Sinne des RDG).

## Installation & Start

**⚠️ Noch keine Freigabe für echte Mandate.** [Gesamtsicherung und offene Tests](docs/SICHERUNG.md#13-getestet-und-nicht-getestet).

### Mit Docker (empfohlen, auch auf einem NAS)

Eine Zeile in einer SSH-Anmeldung auf dem Gerät. Nötig ist nur Docker mit Compose:

```bash
curl -fsSL https://raw.githubusercontent.com/b3nb0x/FEE-Agent/main/install.sh | sh
```

Ohne `curl`: `wget -qO- https://raw.githubusercontent.com/b3nb0x/FEE-Agent/main/install.sh | sh`.
Verlangt Docker `sudo`, dann `… | sudo sh`. Die Zeile lädt alles in den Unterordner `fee-agent`
und stellt dann Fragen:

| Frage | Auswahl |
|---|---|
| Erreichbarkeit | Adresse im Browser, erlaubte Netze, Ports, auf Wunsch nur eine Adresse des Geräts |
| Paperless-ngx | ohne, mitgeliefert (mit E-Rechnungs-Plugin) oder ein vorhandener Container auf demselben Gerät |
| KI | lokale KI im selben Gerät, auf Wunsch Verbindungen nach außen für einen KI-Rechner oder die Cloud |
| Speicherort | Docker-Volumes oder ein Ordner, z. B. auf dem Datenträger des NAS |
| beA-Posteingang, Sicherungsziel | vorhandene Ordner des Geräts |
| Abbilder | fertig von GitHub laden (amd64/x86_64 und arm64/aarch64) oder auf dem Gerät bauen |
| Start | startet alles, verbindet Paperless, legt den ersten Admin an und holt das Zertifikat `fee-ca.crt` |

Danach auf jedem Gerät das [Zertifikat einrichten](docs/INSTALLATION.md#zertifikat-auf-den-geräten-einrichten)
und die [Adressen prüfen](docs/INSTALLATION.md#adressen-der-geräte-prüfen-pflicht). **Vorher auf
keinem Gerät anmelden.**

- Nach außen hat nur Caddy (HTTPS) einen Zugang. Alle anderen Dienste liegen in eigenen
  Docker-Netzen ohne Internet.
- Dieselbe Zeile noch einmal holt den neuesten Stand und fragt mit den bisherigen Angaben als
  Vorgabe. `.env`, `geheimnisse/` und die Daten bleiben. Danach `docker compose up -d --wait`.
- 32-Bit-Geräte gehen nicht. Auf arm64 ist bisher nur der Bau der Abbilder geprüft, nicht der Betrieb.
- Alles Weitere (Voraussetzungen, eigenes Zertifikat, Update, Rückweg, Fehlerhilfe):
  [docs/INSTALLATION.md](docs/INSTALLATION.md).

### Ohne Docker (ein Rechner, zum Ausprobieren)

```bash
git clone https://github.com/b3nb0x/FEE-Agent.git
cd FEE-Agent
./run.sh
```

Dann im Browser öffnen: **http://localhost:8765**

`run.sh` legt beim ersten Start eine virtuelle Python-Umgebung an und installiert FastAPI/uvicorn.
Vor der ersten Anmeldung den [ersten Admin anlegen](#konten-und-passwörter). Ohne Docker gibt es
kein Paperless, keine KoSIT-Prüfung von Haus aus und HTTPS nur mit `tls.sh` (siehe
[Sicherheit und Grenzen](#sicherheit-und-grenzen)).

### KI-Modell

**Modell einbinden** (Seite „Verwaltung"). Lokale Modelle und Cloud-Modelle haben getrennte
Bereiche. Cloud-Modelle brauchen eine [Freigabe je Fall](#cloud-ki-je-fall-freigeben):

| Szenario | Endpoint | Modell |
|---|---|---|
| **LM Studio** (lokal, GPU) | `http://localhost:1234/v1` | leer lassen oder Name des geladenen Modells |
| llama.cpp (lokal) | `http://localhost:8080/v1` | Name des geladenen Modells |
| Docker: lokale KI im selben Gerät | `http://10.231.77.34:8080/v1` | Vorlage „Lokale KI im selben Gerät (Docker)" |
| Cloud (OpenRouter, Mistral, …) | `https://openrouter.ai/api/v1` | z. B. `mistralai/mistral-large` + API-Key |

**LM Studio** (empfohlen für den lokalen Betrieb):
1. Modell laden (Register „Chat"): bei 6 GB VRAM ein 7–8B-Modell in **Q4_K_M** (z. B. `Meta-Llama-3.1-8B-Instruct` oder `Mistral-7B-Instruct`)
2. Register **„Developer"** → **„Start Server"** (Standard-Port 1234)
3. In der FEE-Agent-GUI (Seite „Verwaltung"): Endpoint `http://localhost:1234/v1` eintragen

llama.cpp alternativ:
```bash
./llama-server -m <modell>.gguf --port 8080
```

**Mit Docker** gibt es eine lokale KI als eigenen Dienst ohne Internet (Profil `ki-lokal`,
Vorgabe Ministral 3 3B, Apache-2.0, nur CPU). Sie gilt als lokal und braucht keine Freigabe.
Einschalten, Speicherbedarf, gemessenes Tempo und Grenzen kleiner Modelle:
[docs/INSTALLATION.md](docs/INSTALLATION.md#lokale-ki-im-selben-gerät).

## OCR-/Dokumenten-Werkzeuge (optional, für Dokument-Aufnahme)

Im Docker-Abbild sind sie schon enthalten. Ohne Docker:

```bash
# Debian/Ubuntu/Mint:
sudo apt-get install tesseract-ocr tesseract-ocr-deu poppler-utils libreoffice
# Fedora/Nobara:
sudo dnf install tesseract tesseract-langpack-deu poppler-utils libreoffice
```

Unterstützte Typen: PDF (Text-Layer + Scan-OCR), Bilder (JPG/PNG/TIFF), Word (doc/docx/odt/rtf), Excel (xls/xlsx/ods → csv).

## Oberfläche

- **Fälle:** nach Rechtsgebiet gruppiert, filterbar, mit Status, Zahlen und nächster Frist
- **Fall:** Übersicht (Akte, Kontakte, Notizen, Portal), Dokumente, Fristen, KI-Analyse,
  Schriftverkehr, Einwilligungen, Abrechnung, Protokoll (nur Admin). Jede Seite hat eine eigene Adresse.
- **KI-Analyse:** läuft im Hintergrund, zeigt jeden Schritt, wird beim Fall gespeichert und
  lässt sich abbrechen. Bereits gesendete Daten lassen sich dabei nicht zurückholen. Nach
  einem Neustart gelten laufende Analysen als abgebrochen.
- **Fristen:** Wiedervorlage und Termine über alle Fälle, Kalenderdatei
- **Werkzeuge:** RVG-Rechner und Vorlagen
- **Kanzleirechnungen, Archiv, Verwaltung** (nur Admin): Rechnungen an die Kanzlei,
  Wiederherstellen und Löschen, KI-Modell, Kanzleidaten,
  Nutzer, Sicherung, Protokoll
- **Mandatsanfrage:** öffentliches Formular unter `/anfrage`, erreichbar nur aus erlaubten Netzen.
  Aus, bis ein Admin einen Datenschutzhinweis freigibt (siehe unten).

Aufbau: [docs/ARCHITEKTUR.md](docs/ARCHITEKTUR.md) · Anforderungen und Nachweise:
[docs/ANFORDERUNGEN.md](docs/ANFORDERUNGEN.md)

## Mandate-Speicherort

Standard: `~/FEE-Mandate` – überschreibbar mit `FEE_MANDATE_DIR=/pfad ./run.sh`.

## Subagenten

| Subagent | Aufgabe |
|---|---|
| `analyse` | Sachverhalt strukturieren, Fakten/Lücken/Risiken |
| `recherche` | Normen + Urteile verifiziert (Fundstellen-Pflicht) |
| `pruefung` | Gutachtenstil-Prüfung mit Gegenansichten |
| `planung` | Fristen ⚠️, Rechtsweg, Arbeitspakete |
| `darstellung` | Berichte/Schriftsatz-Entwürfe (nie versandfertig ohne Freigabe) |
| `dokumente` | OCR-Aufnahme, Original-Schutz |
| `mandant` | Registry, Mandatstrennung, Merge nur nach Bestätigung |

Jeder Subagent hat eine eigene `SOUL.md` (Mission + Regeln) in `subagents/<name>/`.

## Eingebaute Fähigkeits-Module (nach den Hermes-Plugins headroom, graphify, memory)

| Modul | Vorbild | Was es für Master + Subagenten tut |
|---|---|---|
| `feeagent/headroom.py` | headroom | Schwere Jobs (OCR, LibreOffice) laufen nur bei genug freiem RAM, eine nach der anderen, mit Queue und sauberer Fehlermeldung statt Absturz. Status: `GET /api/headroom` |
| `feeagent/graph.py` | graphify | Mandats-Wissensgraph: extrahiert Normen, Daten, Beträge, Aktenzeichen und die Kontakte des Falls aus allen Dokumenten-Volltexten, jeweils mit Fundstelle. Der Reiter „Zusammenhänge" im Fall zeigt, welche Dokumente welche Begriffe teilen – Subagenten erhalten die Graph-Zusammenfassung statt ganzer Dokumente (Token-Ersparnis). `GET /api/mandates/{slug}/graph`, gespeichert als `graph.json` |
| `feeagent/memory.py` | memory | Sitzungsübergreifendes Mandats-Gedächtnis: Fakten/Fristen als Einträge in der Datenbank; der Workflow destilliert Subagenten-Ergebnisse automatisch in Memory-Einträge und lädt das Memory beim nächsten Lauf als Kontext. `GET/POST /api/mandates/{slug}/memory` |

## Beziehung zu F.E.E.

FEE-Agent ist die Orchestrierungsschicht; F.E.E. (`b3nb0x/F.E.E.`) liefert das juristische Handwerk (Skills, Instincts, Security, Mandatskonvention). Beide Repos können unabhängig genutzt werden: F.E.E. in Hermes/Claude Code, FEE-Agent als eigenständiges Programm.

## Lizenz

Apache License 2.0 (siehe `LICENSE`)

## Sicherheit und Grenzen

- **Zugriff:** nur mit eigenen [Konten und Passwörtern](#konten-und-passwörter). Sitzungen
  enden nach 12 Stunden.
- **Erlaubte Netze ohne Docker:** das eigene /24-Netz, dazu (wegen Docker) **immer** `172.16.0.0/12` und
  `192.168.0.0/16`. Das können auch Gäste-, VPN- oder Geräte-Netze sein: dort per Firewall
  sperren. Weitere Netze lassen sich mit `FEE_TRUSTED_NETS` ergänzen, z. B. `10.20.0.0/24`.
- **Erlaubte Netze mit Docker:** nur `FEE_TRUSTED_NETS`. Fehlt der Wert oder ist er falsch, ist
  alles gesperrt. Auf jedem neuen Gerät die
  [Adressen prüfen](docs/INSTALLATION.md#adressen-der-geräte-prüfen-pflicht).
- **Nur dieser Rechner:** `FEE_BIND=127.0.0.1 ./run.sh` sperrt den direkten
  Netzwerkzugriff (nicht im Container verwenden).
- **HTTPS im Netzwerk:** `./tls.sh <LAN-IP>` erzeugt ein selbstsigniertes Zertifikat
  (397 Tage) in `~/.config/fee-agent/tls`. Danach `FEE_TLS_CERT` und `FEE_TLS_KEY`
  auf `cert.pem` und `key.pem` setzen. Dann gibt es `http://localhost:8765` nur auf
  diesem Rechner und `https://<LAN-IP>:8766` (`FEE_TLS_PORT`) im Netzwerk. Beim
  ersten Aufruf auf jedem Gerät den SHA-256-Fingerabdruck mit der Ausgabe von
  `tls.sh` vergleichen. Weicht er ab: nicht anmelden. `key.pem` nie weitergeben. Bei
  neuer IP oder vor Ablauf `tls.sh` erneut ausführen und FEE-Agent neu starten.
- **Ohne diese Einstellung kein HTTPS** (außer mit Docker): Passwörter laufen unverschlüsselt
  durchs Netz.
- **Eigener Proxy ohne Docker:** `X-Forwarded-For` und `X-Forwarded-Proto` gelten nur von der
  einen Adresse in `FEE_PROXY_IP`, sonst nie, auch nicht von diesem Rechner. Ohne diese
  Angabe sieht FEE-Agent nur die Adresse des Proxys, und ein Proxy auf diesem Rechner
  (`127.0.0.1`) ist immer erlaubt. Mit der Angabe gelten nur noch die Netze aus
  `FEE_TRUSTED_NETS`, und auch `localhost` ist gesperrt. **`127.0.0.1` nur eintragen, wenn
  sonst niemand Programme auf diesem Rechner startet.** Der Proxy muss beide Angaben selbst
  setzen, Werte des Clients verwerfen und den `Host`-Header (mit Port) weitergeben.
- **Cloud-Modelle** erhalten Mandatsinhalte. Vorher Berufsgeheimnis (§ 203 StGB,
  § 43e BRAO) und Datenschutz klären oder ein lokales Modell verwenden. Sie sind nur mit einer
  Freigabe des Falls nutzbar, dazu kommt eine Bestätigung vor jeder Analyse. Als lokal gelten nur `localhost` und
  private IP-Adressen (z. B. `192.168.1.5`). Andere Namen gelten als extern, außer sie
  stehen genau so in `FEE_LOKALE_HOSTS` (kommagetrennt, Standard leer). Dort nur Namen
  eintragen, die sicher im eigenen Netz bleiben. Umleitungen des Endpoints werden
  abgelehnt, Proxy-Einstellungen gelten nur für externe Endpoints. Leitet ein lokaler
  Dienst selbst an die Cloud weiter, wird das nicht erkannt.
- **Fristen** sind Vorschläge. Monate/Jahre werden nach §§ 187, 188 BGB berechnet.
  Fällt ein Fristende auf Samstag, Sonntag oder einen Feiertag, zeigt FEE-Agent überall, wo
  die Frist erscheint (Fall, Wiedervorlage, Kalenderdatei), den Hinweis „nach § 193 BGB ggf.
  <nächster Werktag>". Gespeichert bleibt das frühere, sichere Datum; übernehmen kann man den
  Hinweis nur ausdrücklich beim Bearbeiten der Frist. § 193 gilt nicht für jede Frist (z. B.
  nicht für den Fristbeginn, nicht immer bei Ereignisfristen). Feiertage rechnet FEE-Agent
  selbst, je Bundesland (Verwaltung → Kanzlei). Ohne Bundesland zählen nur die bundesweiten,
  mit Warnung. Feiertage einzelner Gemeinden (Mariä Himmelfahrt in Bayern, Augsburger
  Friedensfest, Fronleichnam in Teilen Sachsens und Thüringens) rechnet FEE-Agent nicht, er
  weist nur darauf hin. Zustellung, Fristbeginn und Vollständigkeit immer selbst prüfen.
- **Fristen mit KI suchen** (Fall → Dokumente, je Dokument): Das Modell (lokal oder Cloud mit
  Freigabe des Falls, wie bei der KI-Analyse) nennt nur ein wörtliches Zitat und ein Datum
  oder eine Dauer. FEE-Agent übernimmt einen Vorschlag nur, wenn das Zitat wörtlich im
  Dokumenttext steht und das Datum im Zitat; Dauern rechnet FEE-Agent selbst (§§ 187, 188 BGB),
  nie das Modell. Treffer erscheinen als „auto: KI, ungeprüft", werden nie automatisch
  bestätigt und nie im Portal gezeigt. Gelesen werden höchstens 15.000 Zeichen; XML-Dateien
  (E-Rechnungen) sind ausgenommen. Fehlende Fristen sind möglich.
- **Recherche:** Das Modell hat keinen Zugriff auf Gesetzes- oder
  Urteilsdatenbanken. Jede Fundstelle selbst prüfen.
- **Kollisionsprüfung** vergleicht nur eingetragene Kontakte (Mandant/Gegner).
- **Rechnungen:** Pflichtangaben vorher unter „Verwaltung" (Kanzlei) und im
  Mandat (Empfänger) speichern. Sie werden in der Rechnung festgeschrieben. Nur Admins
  erstellen und stornieren, alles steht im Protokoll. Möglich sind:
  - **Positionen:** freigegebene Zeiten (Zeithonorar), Auslagen (Text und Nettobetrag,
    umsatzsteuerpflichtig wie die Rechnung, z. B. Nr. 7000, 7003–7005 VV RVG),
    RVG-Gebühren (VV-Nummer, Bezeichnung, Satz, Gegenstandswert; den Betrag rechnet der
    Server nach § 13 RVG, Satz und Gegenstandswert stehen auf der Rechnung) und die
    Pauschale Nr. 7002 VV RVG (20 % der RVG-Gebühren dieser Rechnung, höchstens 20 €; nie
    aus dem Zeithonorar). Rundung je Position kaufmännisch auf Cent, Summen aus den
    gerundeten Positionen.
  - **Vorschussrechnung (§ 9 RVG):** Text und Nettobetrag oder RVG-Positionen, in der
    XRechnung Typ 386 (Anzahlungsrechnung). Der KoSIT-Validator akzeptiert 386, meldet aber
    die Warnung BR-DE-17 (XRechnung nennt 386 nicht unter den empfohlenen Codes); 326
    (Teilrechnung) wäre warnungsfrei, beschreibt aber eine schon erbrachte Teilleistung und
    passt deshalb nicht zum Vorschuss. Ist sie als bezahlt markiert, lässt sie sich in
    einer späteren Rechnung desselben Falls einmal anrechnen (Schlussrechnung): volle
    Umsatzsteuer auf die ganze Leistung, Vorschüsse brutto abgezogen (mit ihrer Steuer
    genannt), in der XRechnung TotalPrepaidAmount und Verweis auf die Vorschussrechnung.
  - **Storno:** neue Nummer aus demselben Nummernkreis, Typ 381, Verweis auf Nummer und Datum
    des Originals, gleiche Positionen und Beträge (im Ausdruck negativ). Das Original bleibt
    unverändert und gilt als „storniert", seine Zeiten werden für eine korrigierte Rechnung
    wieder frei. Jede Rechnung nur einmal, ein Storno nie stornieren. Bei bezahlten Rechnungen
    die Rückzahlung selbst veranlassen. Ein angerechneter Vorschuss wird erst frei, wenn die
    Schlussrechnung storniert ist.

  **Grenzen:** nur Deutschland, 19 % USt. oder § 19 UStG. Ausland, Reverse Charge, andere
  Steuersätze und durchlaufende Posten (z. B. verauslagte Gerichtskosten, die steuerlich
  eigens zu behandeln sind) fehlen bewusst. Ohne Zeiten nennt die Rechnung als Leistungsdatum
  das Rechnungsdatum. **Die steuerliche und berufsrechtliche Prüfung (UStG, § 10 RVG) bleibt
  beim Anwalt bzw. Steuerberater.**
- **XRechnung und KoSIT-Prüfung:** Im Docker-Abbild prüft der offizielle
  [KoSIT-Validator](https://github.com/itplr-kosit/validator) 1.6.3 mit der Konfiguration
  XRechnung 3.0.2 (2026-08-31) jede neue Rechnung beim Erstellen. Das erste Ergebnis wird
  unveränderlich gespeichert und in der Rechnungsliste gezeigt, Meldungen aufklappbar. Der
  Dateiname sagt, was gilt: `…-xrechnung.xml` (bestanden), `…-xrechnung-abgelehnt.xml`
  (nicht versenden, erst die Meldungen klären), `…-xrechnung-ungeprueft.xml` (ohne Validator,
  z. B. bei einer Installation ohne Docker und Java, oder Prüfung gescheitert). Eine
  abgelehnte Rechnung ist trotzdem erstellt (Nummer vergeben, Zeiten berechnet). Alte
  Rechnungen ohne Ergebnis werden beim Herunterladen geprüft. XML-Rechnungen an die Kanzlei
  werden beim Hochladen geprüft und auch bei Ablehnung als Beleg gespeichert. **Der
  Validator prüft Form und Regeln (EN 16931, XRechnung), nicht die steuerliche Richtigkeit.**
  Validator und Konfiguration stehen unter der Apache-2.0-Lizenz und werden beim Bau mit
  fester Prüfsumme geladen. Ohne Docker: `FEE_KOSIT_JAR` (Validator-JAR) und
  `FEE_KOSIT_KONF` (Ordner mit `scenarios.xml`) setzen, Java 21 nötig.
- **Portal-Link:** zeigt ohne Anmeldung den Abschnitt „## Sachverhalt" der Akte
  und offene Fristen (keine Notizen, Vorfristen oder ungeprüften Auto-Fristen).
  Gilt 30 Tage und kann gesperrt werden. Ältere Links ohne Ablauf sind ungültig.
- **Grenzen:** Uploads bis 50 MB (`FEE_MAX_UPLOAD_MB`), Mandatsanfragen
  bis 64 KB und höchstens 5 pro Stunde und Gerät.
- **Export:** enthält von den Einstellungen nur Endpoints, Modelle, Stundensatz und
  Kanzleidaten, nie Zugangsdaten. Die Freigaben sind samt Fundstelle enthalten.
- **Kalender (ICS):** enthält Mandatsnamen und Termintitel, aber keine Fristtexte.
  Er ist eine Momentaufnahme und ersetzt keine Fristenkontrolle.

## Konten und Passwörter

FEE-Agent hat eigene Konten, unabhängig von den Konten des Rechners. Es gibt kein
Standardpasswort, und über das Netz lässt sich kein erster Admin einrichten.

**Ersten Admin anlegen** oder ein vergessenes Admin-Passwort ersetzen, auch im laufenden
Betrieb. Den Befehl im Ordner von FEE-Agent in einem Terminal starten. Er fragt das Passwort
zweimal verdeckt ab:

```bash
./.venv/bin/python -m feeagent.konto NAME                        # Standard-Installation
docker compose exec fee-agent python -m feeagent.konto NAME      # laufender Container
docker compose run --rm fee-agent python -m feeagent.konto NAME  # Container läuft nicht
```

In der Standard-Installation denselben Systemnutzer und dieselbe `FEE_DB_PATH` wie für den
Server nutzen. Prüfe den angezeigten Datenbankpfad. Meldet der Befehl unerwartet, dass der Name
**neu** ist, mit Strg+C abbrechen und Name und Pfad prüfen. Konten ohne Admin-Rechte ändert
er nicht. Eine Sperre nach fünf Versuchen hebt er nicht auf: fünf Minuten warten.

- **Weitere Konten** legt ein Admin in der „Verwaltung" an. FEE-Agent zeigt das zufällige
  Startpasswort genau einmal. Gib es persönlich weiter. Vor einem eigenen Passwort sind damit
  nur der Passwortwechsel und das Abmelden möglich. Es läuft nicht ab. Wird es nicht
  gebraucht, das Konto löschen.
- **Passwort vergessen:** Ein Admin setzt es genauso zurück. Bisherige Sitzungen enden sofort.
- **Passwort ändern** (oben auf jeder Seite): nur mit dem bisherigen Passwort, 12 bis 128
  Zeichen. Alle anderen Sitzungen des Kontos enden.
- **Speicherung:** nur als scrypt-Hash mit eigenem Salt (N=2^17, r=8, p=1). Eine Prüfung braucht
  rund 128 MB Arbeitsspeicher, höchstens zwei laufen gleichzeitig.

**Update von einer Version mit Linux-Konten:** vorher sichern und die alte Version beenden. Nutzer
und Rollen bleiben, haben aber **noch kein Passwort**. Nach dem Update mit dem Befehl oben
einen vorhandenen Admin mit genau seinem bisherigen Namen freischalten. Er setzt dann in der
„Verwaltung" die Passwörter aller anderen zurück. Nicht mehr benötigte Konten löschen.
Admins ohne Passwort zählen nicht als letzter Admin. In Docker entfallen Nutzer, die
mit `useradd` im Container angelegt wurden.

**⚠️ Zurück zu einer Version mit Linux-Konten:**
- Vorher in der „Verwaltung" alle Konten löschen, zu denen nicht **dieselbe Person** ein
  gleichnamiges Linux-Konto hat. Die alte Version prüft wieder nur das Linux-Passwort: Wer das
  passende Linux-Konto hat, bekäme sonst den Zugriff. Mindestens ein Admin braucht
  ein passendes Linux-Konto. Gibt es **gar keinen** Nutzer, wird dort das erste angemeldete
  Linux-Konto Admin. Dann FEE-Agent beenden.
- Die alte Version braucht wieder `python-pam` (`./.venv/bin/pip install -r requirements.txt`,
  in Docker das Image neu bauen).
- **Ändert die alte Version auch nur einen Nutzer, löscht die Datenbank alle Passwörter.**
  So erbt kein neues Konto mit gleichem Namen ein altes Passwort. Nach dem erneuten
  Update wieder mit dem Befehl beginnen. Ohne Änderung gelten die bisherigen Passwörter weiter.

## Cloud-KI je Fall freigeben

Ohne Freigabe nutzt ein Fall nur das lokale Modell. Ist keins eingerichtet, gibt es dort
keine KI-Analyse. FEE-Agent weicht nie von selbst auf die Cloud aus.

1. **Ziele einrichten** (Admin, „Verwaltung"): „Lokales Modell" erlaubt nur `localhost`,
   private IP-Adressen und `FEE_LOKALE_HOSTS`, aber keine Modelle mit der Endung `:cloud` oder
   `-cloud`. „Cloud-Modell" verlangt `https://`, außer bei einem bekannten lokalen Dienst,
   der an die Cloud weiterleitet. Leitet ein Dienst unbemerkt weiter, erkennt FEE-Agent das
   nicht. Alles unter „Cloud-Modell" braucht eine Freigabe.
2. **Rechtlich klären:** § 203 StGB, § 43e BRAO, DSGVO und Anbietervertrag.
3. **Freigeben** (Admin, Fall → KI-Analyse): Text bestätigen und die Fundstelle der Klärung
   angeben. **FEE-Agent speichert nur diese Bestätigung und prüft nicht, ob die Nutzung
   zulässig ist.** Sie gilt nur für diesen Fall und genau diese Adresse und dieses Modell.
   Keine Freigabe entsteht automatisch.

- **Widerruf:** bricht wartende und laufende Cloud-Analysen des Falls ab und verwirft spätere
  Antworten. Eine schon gesendete Anfrage lässt sich nicht zurückholen.
- **Neue Cloud-Adresse oder neues Modell:** widerruft alle Freigaben, auch wenn danach
  wieder das alte Ziel eingetragen wird. Ein neuer API-Key widerruft nichts, beendet aber
  laufende Analysen mit diesem Ziel, denn der alte Key wird nicht weiter benutzt.
- **API-Keys:** Ist ein Key für einen anderen Anbieter gespeichert, lehnt FEE-Agent ihn ab,
  auch bei „Verbindung testen" und „Modelle laden".
- **Archivieren und Wiederherstellen** widerrufen die Freigabe. In **neuen Sicherungen** sind
  alle Freigaben widerrufen, nach dem Wiederherstellen müssen sie also neu erteilt werden.

**Nach dem Update** ist kein Fall freigegeben. Eine bisherige externe Adresse, auch ein
lokaler Endpoint mit einem `:cloud`- oder `-cloud`-Modell, gehört samt Modell und Key zum
Cloud-Modell. Das lokale Modell ist dann leer. Bis zum ersten Speichern ändert sich an den
gespeicherten Einstellungen nichts. Offene Seiten neu laden: Alte Fenster können die
KI-Einstellungen nicht mehr speichern.

**⚠️ Zurück zu einer älteren Version:** Ältere Versionen beachten keine Freigaben.
- Wurden die KI-Einstellungen in der neuen Version **noch nie gespeichert**, nutzt die alte
  Version die bisherige Cloud-Adresse weiter, nur mit der Bestätigung vor der Analyse. Wurden
  sie **gespeichert**, sieht sie nur das lokale Modell.
- **⚠️ Ohne den nächsten Schritt kann jeder angemeldete Nutzer in der alten Version den
  Cloud-API-Key abrufen**, auch wenn die Oberfläche ihn nicht zeigt. Wurde er ausgelassen, den
  Key beim Anbieter sperren.
- **Zwingend vorher alle laufenden Analysen abbrechen.** Dann unter „Cloud-Modell" die Adresse
  löschen und speichern. Das widerruft alle Freigaben, und die alte Version kann das
  Cloud-Ziel nicht mehr nutzen. Danach FEE-Agent beenden.
- Ältere Versionen widerrufen Freigaben beim Archivieren nicht. Löschen sie einen Fall
  endgültig, entfernt die Datenbank auch seine Freigaben. Das klappt nicht bei sehr alten
  Fällen ohne Eintrag in `mandate_meta`. Deshalb den Schritt oben trotzdem ausführen.

## Datenschutzhinweis für Online-Anfragen

**⚠️ Nach dem Update ist `/anfrage` aus, auch in bestehenden Installationen**, bis ein
Admin einen Hinweis freigibt. Vorhandene Anfragen bleiben unverändert.

1. „Verwaltung" → „Datenschutzhinweis": Die Vorlage übernimmt nur Name, Anschrift,
   Telefon und E-Mail aus den Kanzleidaten. Alles andere sind Platzhalter in `[[ ]]`.
2. Text ergänzen und **rechtlich prüfen lassen**. FEE-Agent prüft ihn nicht rechtlich.
3. Als Entwurf speichern und freigeben. Das geht erst ohne Platzhalter.

Fassungen ändern sich nie. Eine neue Freigabe löst die alte ab, eine frühere lässt sich nur
als neuer Entwurf wieder verwenden. Bei jeder Anfrage wird die Nummer der gültigen Fassung
gespeichert. Ändern sich später Kanzleidaten, warnt die Verwaltung, der Text bleibt aber
gleich. Der Hinweis gilt nur für dieses Formular.

**⚠️ Zurück zu einer älteren Version: Das Formular ist dann wieder offen, OHNE den
Hinweis.** Vorher den Zugriff auf `/anfrage` und `/api/anfrage` sperren, z. B. am Proxy. Nach dem
Wiederherstellen einer Sicherung gilt der Stand aus der Sicherung: Bitte prüfen, ob die
richtige Fassung aktiv ist.

## Unterschriften im Fall

Für Empfangsbestätigungen und einzelne Einwilligungen, z. B. eine Entbindung von der
Schweigepflicht. **Keine qualifizierte elektronische Signatur und kein Identitätsnachweis:
Die Kanzlei prüft die Identität selbst. Eine Unterschrift gibt Cloud-KI nie frei.**

1. **Texte** (Admin, „Verwaltung"): anlegen, **rechtlich prüfen lassen** und freigeben. Vorlagen
   für Einwilligungen enthalten nur Platzhalter. Je Einwilligung ein eigener Text. Eine
   Empfangsbestätigung ist keine Einwilligung. Der Hinweis für Online-Anfragen deckt
   vielleicht nicht das ganze Mandat ab.
2. **Code** (Fall → Einwilligungen): Text wählen und Namen eintragen. Der Code gilt 15 Minuten
   für eine Unterschrift.
3. **Unterschreiben:** auf einem Tablet oder Handy **ohne Anmeldung** `/unterschrift` öffnen und
   den Code eingeben, nur aus erlaubten Netzen und möglichst über HTTPS. Nie ein angemeldetes
   Gerät weitergeben. Dort lässt sich auch der Name eintippen oder der Vorgang ohne
   Unterschrift beenden.

- Gespeichert werden Name, Art, Titel und genauer Text, Methode, Zeitpunkt, der Nutzer, der den
  Code erstellt hat, und beim Zeichnen das Bild in Schwarz-Weiß. Druck, Tempo und Bewegung
  werden nicht gespeichert. Zum Schutz vor Missbrauch hält FEE-Agent IP-Adressen bei falschen
  Codes kurz im Arbeitsspeicher.
- **Unterschriften sind personenbezogene Daten.** Nimm sie in den Datenschutzhinweis für das Mandat
  und in deine Löschregeln auf. Der Hinweis für Online-Anfragen reicht dafür vielleicht nicht.
  Sie stehen auch im Export (Bild als Base64) und in Sicherungen. Archivieren behält sie,
  endgültiges Löschen entfernt sie aus der Datenbank, nicht aus vorhandenen Kopien.
- **Widerruf:** nur bei Einwilligungen und Entbindungen. Er gilt für die Zukunft, der Eintrag bleibt
  als widerrufen sichtbar. Bei archivierten Fällen trägt ein Admin ihn im **Archiv** ein. Der Fall
  bleibt dabei archiviert, Archivdatum und Richtwert nach § 50 BRAO bleiben. Was praktisch folgt,
  muss die Kanzlei selbst veranlassen.
- **Zurück zu einer älteren Version:** Unterschriften sind dort unsichtbar, und Widerrufe lassen
  sich nicht eintragen. Löscht sie einen Fall, entfernt die Datenbank auch dessen
  Unterschriften. Ein neuer Fall mit gleichem Namen erbt sie nicht. Die älteren Exporte enthalten
  sie nicht.

## Fälle archivieren und löschen

1. **Archivieren** (Admin): umkehrbar. Bei offenen Fristen wird gewarnt; sie bleiben
   in der Wiedervorlage.
2. **Endgültig löschen** (Admin, nur im Archiv): Grund wählen und Kurznamen eintippen.
   Löscht Ordner und Datenbankeinträge **unwiderruflich**. Im Protokoll bleiben nur
   Zeit, Nutzer, Aktion und Löschgrund unter einer neutralen Kennung.

- Fälle mit Rechnungen sind acht Jahre ab Ende des Ausstellungsjahres gesperrt
  (§ 14b UStG).
- Handakten: sechs Jahre ab Ende des Jahres, in dem der Auftrag endete (§ 50 BRAO).
  Dieses Datum kennt FEE-Agent nicht, er zeigt nur einen Richtwert ab der Archivierung.
  Diese und weitere Pflichten (z. B. § 147 AO, laufende Verfahren, Haftung) selbst prüfen.
- **Nicht sofort gelöscht werden** Kopien in automatischen Sicherungen (siehe
  [docs/SICHERUNG.md](docs/SICHERUNG.md)) und in Paperless. Dafür entstehen Löschaufträge, die
  bis zur Bestätigung in der „Verwaltung" stehen. **Gar nicht gelöscht werden** Kopien in Sicherungen von Hand, im beA-Posteingang, aus der früheren Übergabe
  an Paperless (Eingangsordner), in Gesamtsicherungen, bei KI-Anbietern und in heruntergeladenen Dateien. Auch Serverprotokolle können Kurznamen
  enthalten. Auf SSDs und in Dateisystem-Snapshots können Reste bleiben; dagegen hilft
  eine verschlüsselte Festplatte.

## Sicherung und Wiederherstellung

**Mit Docker und Paperless reicht die FEE-Sicherung allein nicht.** `docker/sichern.sh` sichert
zusätzlich FEE-Agent, Paperless, Valkey, `geheimnisse/` und `.env` als gemeinsamen Stand
(ohne Caddys CA). `docker/wiederherstellen.sh` spielt eine solche Gesamtsicherung nur in eine
leere Installation zurück, zunächst als Probe:
[Gesamtsicherung](docs/SICHERUNG.md#11-gesamtsicherung-mit-docker) und
[Notfallplan zum Ausdrucken](docs/NOTFALLPLAN.md). **Nie von Hand entpacken:** Darin ist die
FEE-Datenbank noch nicht angehalten. Die folgenden Schritte gelten nur für FEE-Sicherungen.

Auf der Seite **„Status"** sehen Admins den Zustand von FEE-Agent und Paperless, den freien
Speicher, offene Übergaben und Löschungen und das Alter der Sicherungen.

„Sicherung erstellen" (nur Admin) legt Datenbank und alle Mandate samt Archiv als
ZIP neben die Datenbank in `sicherungen/` (`FEE_BACKUP_DIR`), auch wenn die
automatische Sicherung eingeschaltet ist. Mit
Passwort wird sie per GnuPG (AES-256) verschlüsselt (`.zip.gpg`) und zur Kontrolle
wieder entschlüsselt. **Das Passwort wird nicht gespeichert: Ohne Passwort ist die
Sicherung verloren.** Ohne Passwort bleibt die ZIP unverschlüsselt. Die Sicherung
enthält auch den API-Key und die Passwort-Hashes aller Konten (mit einem Hash lassen sich
Passwörter ohne Begrenzung der Versuche durchprobieren) und liegt auf demselben Rechner: geschützt
aufbewahren und regelmäßig extern kopieren. TLS-Schlüssel und Systemdienst sind nicht enthalten. Vor dem Speichern wird
jede Sicherung vollständig entpackt und geprüft. Datenbank und Dateien sind kein
gemeinsamer Schnappschuss: Während der Sicherung am besten nichts ändern. Nicht lesbare
Ordner, Sonderdateien und Dateien, die sich ständig ändern, führen zu einem Fehler. Sicherungen
von Hand löscht FEE-Agent nie. Eine entschlüsselte ZIP-Datei lässt sich mit
`python3 -m feeagent.sicherung --pruefen DATEI.zip` erneut prüfen. Das geht nur mit
Sicherungen ab dieser Version.

**Automatische Sicherung (optional, zunächst aus):** täglich, nur verschlüsselt und nur auf
ein NAS (`FEE_BACKUP_EXTERN`). Der private Schlüssel bleibt auf einem anderen Gerät. Anleitung,
Aufbewahrung, Notfall und Grenzen: [docs/SICHERUNG.md](docs/SICHERUNG.md). Docker:
`docker/installieren.sh` fragt nach dem Ordner für das Sicherungsziel. `gpg` ist im Image enthalten.
**⚠️ Ältere Versionen kennen die Automatik nicht. Nach dem Zurückwechseln endet sie ohne
Warnung.**

Verschlüsselte Sicherung zuerst in einem privaten Ordner entschlüsseln:
`umask 077; gpg --output sicherung.zip --decrypt fee-….zip.gpg` (Klartext danach
wieder löschen).

Wiederherstellen: FEE-Agent beenden, aktuelle Daten beiseitelegen (auch
`feeagent.db-wal` und `feeagent.db-shm`), ZIP in einen leeren, privaten Ordner
entpacken, `feeagent.db` an den Ort der Datenbank und den Inhalt von `mandate/`
in das Mandatsverzeichnis kopieren, Zugriffsrechte auf den eigenen Nutzer
beschränken und FEE-Agent starten. Das vorab mit Testdaten üben. `manifest.json` wird dafür
nicht gebraucht. In Sicherungen **dieser Version** ist die Automatik ausgeschaltet. Trotzdem bei einem Test
`FEE_BACKUP_EXTERN` nicht setzen. **Sicherungen aus einer älteren Version** können eine
eingeschaltete Automatik und aktive Cloud-Freigaben enthalten: `FEE_BACKUP_EXTERN` vor dem Start
überall entfernen (auch im Dienst oder in Compose), dann die Automatik ausschalten und alle
Freigaben prüfen. Nach jeder Wiederherstellung auch die Portal-Links prüfen: Inzwischen
widerrufene Links können wieder gelten.

**⚠️ Konten, Rollen und Passwörter gelten wieder wie in der Sicherung**, auch inzwischen
gelöschte Konten und ersetzte Passwörter. Deshalb vor der Freigabe im Netz Nutzer und Rollen
prüfen. Passwörter zurücksetzen, die seitdem geändert wurden, vor allem nach einem Verdacht auf
Missbrauch. Passt kein Admin-Passwort mehr oder stammt die Sicherung aus einer Version mit
Linux-Konten, hilft der Befehl unter [Konten und Passwörter](#konten-und-passwörter). Alle
alten Sitzungen enden mit dem Neustart.

**⚠️ Nach dem Wiederherstellen einer älteren Sicherung können endgültig gelöschte Fälle wieder
da sein. Vor der Nutzung erneut löschen.**

## Tests

```
./.venv/bin/python -m pytest tests/ -q
```

## beA-Bridge (Anwaltspostfach)

beA läuft über das zertifizierte SAFE/OSCI-Protokoll der BRAK – dafür wird der
offizielle beA-Client benötigt. FEE-Agent übernimmt die Kanzlei-Seite:

- **Postausgang:** Fall → Schriftverkehr → Neuer Entwurf. Liegt als
  JSON+Text in `postausgang/bea-outbox/` des Mandats, bereit für den beA-Client.
- **Posteingang:** beA-Client legt Nachrichten in `~/bea-inbox/` ab (mit Docker: der Ordner,
  den `docker/installieren.sh` als beA-Posteingang einträgt) →
  „Posteingang importieren" liest sie als Dokumente ein (inkl. automatischer
  Fristen- und Aktenzeichen-Erkennung).

## Paperless und E-Rechnungen

**E-Rechnungen:** FEE-Agent speichert `.xml`-Dateien unverändert und zeigt ihren Inhalt als Text.
Externe Inhalte und Entities wertet er nie aus. Kaputte Dateien oder solche mit DOCTYPE bleiben
ohne Text gespeichert, mit einem Hinweis. **In XML-Dateien gelten nur Daten direkt nach dem Wort
„Frist" als Frist, bitte selbst prüfen.** Bei PDFs, auch ZUGFeRD, gilt die bisherige Erkennung:
Dort kann auch ein Rechnungsdatum als ungeprüfter Vorschlag erscheinen. FEE-Agent prüft keine
Rechnungen.

**Paperless** (nur mit Docker, [Einrichtung](docs/INSTALLATION.md#paperless-einschalten)) bekommt
auf Wunsch eine Kopie. Mitgeliefert ist ein Paperless-ngx mit E-Rechnungs-Plugin. Ein
[vorhandenes Paperless-ngx auf demselben Gerät](docs/INSTALLATION.md#geführte-einrichtung-auch-für-ein-nas)
lässt sich stattdessen anbinden, es ist aber nicht Teil der Gesamtsicherung und nur mit dem
mitgelieferten Abbild getestet. Das Original bleibt immer in FEE-Agent. Standardmäßig ist die Übergabe
aus. Schaltet ein Admin sie ein, gilt:

- Jedes **neue** Dokument geht mit seinem **ganzen Inhalt** an Paperless, auch E-Mail-Anhänge,
  beA-Nachrichten und Rechnungen an die Kanzlei, dazu jeder Suchbegriff. Fall- und Dateinamen
  werden nicht übertragen, können aber im Inhalt stehen. Vorhandene Dokumente übergibt ein Admin
  einzeln. Nach dem Ausschalten laufen offene Löschungen weiter.
- Dateien mit DOCTYPE und XML, das sich nicht sicher prüfen lässt, sendet FEE-Agent nie. Das gilt
  auch für E-Mails mit HTML-Teil, die eine DOCTYPE-Angabe enthalten. Was Paperless nicht annimmt,
  steht mit Grund beim Dokument, z. B. Rechnungen im Profil BASIC. Word, Excel und E-Mails lehnt
  Paperless hier immer ab (gemessen). Admins können nach einer Ablehnung neu übergeben.
- **„Unklar"** heißt: FEE-Agent weiß nicht sicher, ob es eine richtige Kopie gibt. Er prüft
  weiter, sendet die Datei aber nie erneut, auch nicht von Hand.
- **Endgültig gelöschte Fälle:** FEE-Agent löscht die Kopien samt Papierkorb, aber nur, wenn
  Besitzer und Titel stimmen. Bis alles geprüft ist, bleibt der Auftrag in der „Verwaltung" offen.
  Überträgt jemand eine Kopie in Paperless an einen anderen Besitzer, sieht FEE-Agent sie nicht
  mehr. **Eine Löschung kann dann als erledigt gelten, obwohl es die Kopie noch gibt. Deshalb in
  Paperless nie Besitzer, Titel oder Felder ändern.** Gelöschte Kopien stehen weiter in älteren
  Gesamtsicherungen.
- Der tägliche **Abgleich** meldet fehlende, veränderte und nicht zugeordnete Kopien und
  löscht nichts.

**Rechnungen an die Kanzlei** (Seite „Kanzleirechnungen", nur Admins) gehören zu keinem Fall.
FEE-Agent speichert sie unverändert, löscht sie nicht und gibt sie nie an eine KI. Aufbewahrung
bitte mit der Steuerberatung klären.

**⚠️ Nach dem Wiederherstellen** ist Paperless angehalten: Es wird weder gesendet noch gelöscht.
Starte zuerst den Abgleich, dann „Fortsetzen", dann schalte die Übergabe ein. Bei einer
Probe-Wiederherstellung nicht fortsetzen.

**⚠️ Zurück zu einer älteren Version:** Sie übergibt, prüft und löscht nichts in Paperless. Löscht
sie einen Fall, bleibt der Löschauftrag gespeichert und läuft nach dem nächsten Update. Dort
aufgenommene Dokumente übergibst du danach einzeln. Kanzleirechnungen sind dort unsichtbar,
bleiben aber gespeichert und in den Sicherungen. Fehlen alle anderen Fallordner, kann die
automatische Sicherung der älteren Version das wegen dieses Ordners erst mit einer Warnung statt
mit einem Abbruch melden. **Ihre Sicherungen halten Paperless nicht an** (siehe
[SICHERUNG.md](docs/SICHERUNG.md#10-zurück-zu-einer-älteren-version)).

## Docker und NAS

Die schnellste Installation steht oben unter
[Mit Docker](#mit-docker-empfohlen-auch-auf-einem-nas). [docs/INSTALLATION.md](docs/INSTALLATION.md)
beschreibt Voraussetzungen, Zertifikat, Update und Rückweg. **Wer die alten Compose-Dateien nutzt, liest vor dem Update den Abschnitt
[Umstieg](docs/INSTALLATION.md#umstieg-von-den-alten-compose-dateien).** Dabei wird nichts
gelöscht, und das alte Paperless bleibt auf seiner Version. Ollama ist nicht mehr enthalten,
dafür eine [lokale KI im selben Gerät](docs/INSTALLATION.md#lokale-ki-im-selben-gerät).
