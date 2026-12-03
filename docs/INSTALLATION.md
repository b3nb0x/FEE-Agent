# Installation mit Docker

> **⚠️ Noch keine Freigabe für echte Mandate.** Bitte nur mit erfundenen Daten testen. Die
> [Gesamtsicherung](SICHERUNG.md#11-gesamtsicherung-mit-docker) ist noch nicht auf dem
> Kanzlei-Gerät, mit einem echten NAS und großen Datenmengen getestet. Die Sicherung in der
> „Verwaltung" enthält nur FEE-Agent. Zertifikate sichert keine der beiden.

```
Geräte → Caddy (HTTPS) → FEE-Agent → Paperless (auf Wunsch) → Valkey
```

Nur Caddy ist im Netzwerk erreichbar. Wie alles zusammenhängt, steht in
[ARCHITEKTUR.md](ARCHITEKTUR.md#docker).

## Voraussetzungen

- Linux mit Docker Engine, Docker Compose und `git`. Getestet nur mit Docker 29.10, Compose 5.8
  und amd64. Ältere Versionen kennen den Netzmodus `isolated` vielleicht nicht. Vermutlich bricht dann der
  Start ab. Docker Desktop, Docker ohne root (rootless), SELinux und ARM sind nicht getestet.
  Vorbereitet sind amd64 (x86_64) und arm64 (aarch64). 32-Bit-Geräte gehen nicht.
- Speicherplatz: rund 1,3 GB, mit Paperless rund 6 GB, dazu deine Dokumente. Das Abbild von
  FEE-Agent ist durch Java und den KoSIT-Validator für E-Rechnungen rund 300 MB größer
  (im Test 1,22 statt 0,91 GB).
- Arbeitsspeicher: im Test brauchte FEE-Agent im Ruhezustand rund 40 MB und Paperless rund
  650 MB, bei einer kleinen Rechnung bis 940 MB. Große Scans brauchen deutlich mehr. Jede
  KoSIT-Prüfung einer E-Rechnung braucht rund 7 Sekunden und kurz rund 400 MB (Java, höchstens
  eine Prüfung gleichzeitig). Dazu kommt bis zu 1 GB je Dienst für Zwischendateien
  (`FEE_TMP_GROESSE`). FEE-Agent selbst ist auf 3 GB und 2 Kerne begrenzt (`FEE_SPEICHER`,
  `FEE_CPUS`; auf einem Gerät mit nur einem Kern `FEE_CPUS=1` setzen).
- Eine feste IPv4-Adresse für das Gerät. **Im Router keine Ports freigeben.** Docker kann
  Firewall-Regeln wie ufw umgehen. Ist das Gerät in mehreren Netzen, `FEE_LAN_IP` setzen.

## Installieren

1. Herunterladen und einrichten. Das Skript legt `.env` und zufällige Geheimnisse an. Es
   überschreibt nichts und zeigt keine Werte an:
   ```bash
   git clone https://github.com/b3nb0x/FEE-Agent.git fee-agent
   cd fee-agent
   docker/einrichten.sh
   ```
   Verlangt es `sudo`, dann auch alle folgenden Befehle mit `sudo` starten. **`geheimnisse/` nie
   weitergeben.**
2. In `.env` eintragen:
   - `FEE_ADRESSE`: der Name oder die IPv4-Adresse, die alle im Browser eingeben
   - `FEE_TRUSTED_NETS`: die erlaubten Netze, z. B. `192.168.1.0/24`. Alle anderen sind gesperrt.
     Ist ein Eintrag falsch, ist alles gesperrt.
3. Bauen und starten. Das lädt beim ersten Mal mehrere Hundert MB, mit Paperless mehrere GB:
   ```bash
   docker compose build
   docker compose up -d --wait
   docker compose logs fee-agent    # zeigt die erlaubten Netze oder einen FEHLER
   ```
4. Ersten Admin anlegen. Das Passwort wird zweimal verdeckt abgefragt:
   ```bash
   docker compose exec fee-agent python -m feeagent.konto NAME
   ```
5. Erst das Zertifikat einrichten, dann die Adressen prüfen. **Vorher auf keinem Gerät anmelden.**

### Geführte Einrichtung, auch für ein NAS

Statt der Schritte 1 bis 4 fragt ein Skript alles ab, trägt es in `.env` ein, lädt oder baut
die Abbilder und startet auf Wunsch. Es darf mehrmals laufen, die bisherigen Angaben sind dann
die Vorgaben:

```bash
curl -fsSL https://raw.githubusercontent.com/b3nb0x/FEE-Agent/main/install.sh | sh
```

Ohne `curl` geht `wget -qO- … | sh`. Die Zeile lädt alles in den Unterordner `fee-agent` (anderer
Ordner: `FEE_ZIEL=/pfad` davor setzen) und startet die Fragen. Verlangt Docker `sudo`, dann
`… | sudo sh`. Noch einmal gestartet, holt sie den neuesten Stand, `.env`, `geheimnisse/` und
die Daten bleiben. Mit `git clone` wie in Schritt 1 und danach `docker/installieren.sh` geht es
genauso.

| Frage | Bedeutung |
|---|---|
| Adresse, Netze, Ports | wie Schritt 2. Nach außen hat nur Caddy einen Zugang, alle anderen Dienste liegen in eigenen, abgeschotteten Docker-Netzen. |
| Paperless-ngx | ohne, mitgeliefert (mit E-Rechnungs-Plugin) oder ein **vorhandener Container auf demselben Gerät** |
| Lokale KI, Verbindungen nach außen | siehe die Abschnitte zur KI weiter unten |
| Speicherort | Docker-Volumes oder ein Ordner, z. B. `/volume1/docker/fee`. Darin entstehen `fee-daten`, `paperless-daten` und `paperless-dokumente`. |
| beA-Posteingang, Sicherungsziel | vorhandene Ordner, sie müssen Benutzer 1000 gehören. Zum Sicherungsziel erst `docs/SICHERUNG.md` lesen. |
| Abbilder | fertig von GitHub laden oder auf dem Gerät bauen. Paperless mit Plugin wird immer auf dem Gerät gebaut. |
| Jetzt starten | lädt bei lokaler KI das Modell, startet alles, verbindet Paperless, fragt nach dem Namen des ersten Admins und legt das Zertifikat der CA als `fee-ca.crt` ab. Mit „n“ zeigt das Skript nur die Befehle dafür. |

- Hat das Gerät nur einen Prozessorkern, trägt das Skript `FEE_CPUS=1` ein, bei lokaler KI und
  weniger als vier Kernen auch `FEE_KI_CPUS`. Sonst startet Docker die Dienste nicht.
- **Speicherort später ändern geht nicht** von Hand: nur über Gesamtsicherung und
  Wiederherstellung. Das Skript fragt deshalb nicht mehr danach, sobald es Daten gibt. Die
  Ordner sind weiter Docker-Volumes mit denselben Namen, deshalb gelten `docker/sichern.sh` und
  `docker/wiederherstellen.sh` unverändert. Vor einer Wiederherstellung müssen die Ordner leer
  sein und root gehören.
- **Vorhandenes Paperless:** Nach dem Start verbindet `docker/paperless-verbinden.sh` den
  genannten Container zusätzlich mit dem abgeschotteten Netz von FEE-Agent und legt dort den
  eingeschränkten Nutzer `fee-agent` und das Feld „FEE-ID“ an. Steht in jenem Paperless
  `PAPERLESS_ALLOWED_HOSTS`, muss `paperless` dabei sein. Wird der Container neu angelegt, das
  Skript noch einmal starten. Dieses Paperless hat kein E-Rechnungs-Plugin von FEE-Agent und
  ist **nicht Teil der Gesamtsicherung**. Getestet ist nur das mitgelieferte Abbild.
- Die Auswahl steht in `.env` (`FEE_ORDNER`, `FEE_BEA_ORDNER`, `FEE_SICHERUNG_ORDNER`,
  `FEE_PAPERLESS_CONTAINER`). Daraus schreibt `docker/lokal.sh` die Datei
  `docker-compose.lokal.yml`. Diese Datei nicht von Hand ändern.
- **Fertige Abbilder** gibt es für amd64 (Intel/AMD) und arm64 (aarch64). `FEE_VERSION` in `.env`
  legt eine bestimmte Version fest, ohne Angabe gilt die neueste.

## Zertifikat auf den Geräten einrichten

Caddy erstellt eine eigene Zertifizierungsstelle (CA). Auf dem Server:

```bash
docker compose exec -T caddy cat /data/caddy/pki/authorities/local/root.crt > fee-ca.crt
openssl x509 -in fee-ca.crt -noout -fingerprint -sha256
```

1. Notiere den Fingerabdruck am Server und bring `fee-ca.crt` auf das Gerät.
2. **Vergleiche vor dem Vertrauen den ganzen SHA-256-Fingerabdruck**, z. B. in der
   Zertifikatsansicht oder mit dem Befehl oben. Weicht er ab: nicht importieren, nicht anmelden.
3. Importiere sie als vertrauenswürdige **Stammzertifizierungsstelle** für Websites. Firefox
   hat dafür eine eigene Liste. Das genaue Vorgehen hängt vom System ab und ist hier nicht getestet.
4. Öffne `https://<FEE_ADRESSE>`, bei einem anderen Port mit `:PORT`. Erscheint eine
   Zertifikatswarnung, nicht anmelden.

**⚠️ Wer den privaten Schlüssel der CA hat, kann sich gegenüber diesen Geräten als jede Website
ausgeben.** Er liegt im Volume `caddy-daten`. Nie weitergeben und nur auf Geräten der Kanzlei
vertrauen. Wird das Gerät gestohlen oder stillgelegt, die CA auf allen Geräten entfernen. **Der
Schlüssel ist absichtlich in keiner Sicherung.** Geht das Volume verloren oder wird auf
einem neuen Gerät wiederhergestellt, entsteht eine neue CA. Sie muss auf jedes Gerät, und die
alte muss dort entfernt werden.

**Eigenes Zertifikat:** `cert.pem` (mit Zwischenzertifikaten) und `key.pem` müssen für
`FEE_ADRESSE` gelten. So landen sie nur für Caddy lesbar im Volume:

```bash
for f in cert.pem key.pem; do
  docker compose exec -T caddy sh -c \
    "umask 077; mkdir -p /data/caddy/eigen; cat > /data/caddy/eigen/$f" < "$f"
done
```

Dann in `.env` bei `FEE_CADDY_TLS` das `#` entfernen und `docker compose up -d` ausführen.
Nach jeder Erneuerung die Dateien wieder kopieren und `docker compose restart caddy` ausführen.
Diese Dateien getrennt und geschützt aufbewahren, denn auch sie sichert die Gesamtsicherung nicht.
Caddy warnt nicht vor dem Ablauf. Gilt das Zertifikat nicht für `FEE_ADRESSE`, nutzt Caddy
vielleicht wieder die eigene CA. Deshalb danach das Zertifikat im Browser prüfen.

## Adressen der Geräte prüfen (Pflicht)

Netzsperre und Anmeldesperre wirken nur, wenn FEE-Agent die echten Adressen sieht. Je nach
System ersetzt Docker sie. **Prüfe das auf jedem neuen Gerät und nach Änderungen an Docker:**

1. Öffne FEE-Agent auf **zwei anderen Geräten**, nicht auf dem Server.
2. Sieh auf dem Server nach: `docker compose logs --tail 30 fee-agent`. Zeilen mit
   `10.231.77.19` sind nur die eigene Funktionsprüfung.
3. Bei jedem Gerät muss **seine eigene** IPv4-Adresse stehen (steht in dessen
   Netzwerkeinstellungen).
4. Steht dort bei beiden dieselbe Adresse, die des Routers oder `10.231.77.1` (Docker-Gateway):
   **nicht benutzen.** Das Docker-Gateway ist immer gesperrt, auch wenn es in
   `FEE_TRUSTED_NETS` liegt. Andere Ersatzadressen erkennt FEE-Agent **nicht**: Damit
   könnten alle Geräte als ein erlaubtes Gerät gelten. Nie eine solche Adresse freigeben.
5. Nimm ein Gerät aus einem **nicht** erlaubten Netz, z. B. dem Gäste-WLAN. Es muss
   „Netzwerk nicht erlaubt" zeigen oder darf gar keine Verbindung bekommen.
6. Über die IPv6-Adresse des Servers darf keine Verbindung möglich sein.

Das wurde auf **einem** Linux-PC gemessen, ohne echtes zweites Gerät:

| Zugriff vom Testrechner selbst | Caddy sieht | Ergebnis |
|---|---|---|
| über `localhost` | Docker-Gateway | gesperrt |
| über die eigene LAN-Adresse | diese LAN-Adresse | je nach `FEE_TRUSTED_NETS` |
| aus einem anderen Docker-Netz über die LAN-Adresse | Docker-Gateway | gesperrt |
| über IPv6 (Standard) | keine Verbindung | gesperrt |
| über IPv6, zum Test freigegeben | Docker-Gateway | gesperrt |

Am Server selbst also nicht `localhost` nutzen, sondern `FEE_ADRESSE`. Sie muss dort auf die
LAN-Adresse zeigen, deren Netz erlaubt ist.

## Paperless einschalten

In `.env` bei `COMPOSE_PROFILES=paperless` das `#` entfernen, dann:

```bash
docker compose build
docker compose up -d --wait
```

Dann einmal verbinden, mit `sudo`, wenn auch `einrichten.sh` es verlangte:

```bash
docker/paperless-verbinden.sh
```

Das Skript legt in Paperless das Feld „FEE-ID" und den Nutzer `fee-agent` an. Dieser hat nur fünf
Rechte, kein Passwort und ist kein Admin. Sein Token landet in
`geheimnisse/fee-agent/paperless.json` und wird nicht angezeigt. Das Admin-Passwort braucht das
Skript nicht. Es darf mehrmals laufen: Ein gültiger Token bleibt, ein ungültiger wird
ersetzt. Gibt es schon ein anderes Feld oder einen anderen Nutzer mit diesem Namen, bricht es ab
und ändert nichts.

Danach in FEE-Agent: „Verwaltung" → „Paperless" → „Verbindung testen" und dann „Übergabe
einschalten". Was dabei übertragen wird und was die Zustände bedeuten, steht in der
[README](../README.md#paperless-und-e-rechnungen).

**Der Wechsel auf ein anderes, leeres Paperless ist noch nicht vorgesehen.** FEE-Agent sendet und
löscht dort nichts, denn sonst gälten Löschungen als bestätigt, obwohl es die alten Kopien noch
gibt. `paperless.json` deshalb nie von Hand ändern oder löschen, um das zu umgehen.

Paperless ist im Netzwerk **nicht** erreichbar und hat kein Internet. E-Mail-Abruf, Update-Prüfung, KI und Eingangsordner sind aus. Doppelte
Dateien werden bewusst nicht abgelehnt, denn dieselbe Datei kann in zwei Fällen liegen.
`PAPERLESS_OCR_LANGUAGES` nicht setzen: Das würde beim Start Pakete nachladen.

**`geheimnisse/` gehört fest zu den Paperless-Daten.** Die Gesamtsicherung enthält beides. Geht der Ordner verloren und legt
`einrichten.sh` neue Werte an, behält der vorhandene Paperless-Admin sein **altes** Passwort.

Zum Ausschalten **zuerst** in FEE-Agent die Übergabe ausschalten und warten, bis es keine offenen
Löschungen mehr gibt. Danach `docker compose stop paperless valkey` ausführen und das `#` wieder
eintragen. Sonst bleiben Löschaufträge offen, und FEE-Agent warnt.

## KI auf einem eigenen Rechner oder in der Cloud

Die alte Compose-Datei enthielt Ollama. **Das entfällt.** Stattdessen gibt es eine
[lokale KI im selben Gerät](#lokale-ki-im-selben-gerät). FEE-Agent hat im Docker-Betrieb sonst
**keine** Verbindung nach außen, also auch nicht zu einer anderen KI. So nutzt du einen eigenen
KI-Rechner:

1. Dort einen OpenAI-kompatiblen Dienst starten und per Firewall nur für den FEE-Agent-Server
   freigeben. Viele solcher Dienste haben keine Anmeldung. Über `http://` laufen Mandatsinhalte
   **unverschlüsselt** durchs Netz, also nur über ein vertrauenswürdiges, abgetrenntes Netz oder
   ein VPN.
2. In `.env` bei `COMPOSE_FILE=…` das `#` entfernen und `docker compose up -d` ausführen.
   **Folge:** FEE-Agent erreicht dann auch das Internet, das Kanzleinetz und andere Dienste auf
   dem Server. Docker beschränkt das nicht auf den KI-Rechner. Erlaube deshalb in einer
   Firewall vor dem Server nur die nötigen Ziele. Die Regeln für
   [Cloud-KI](../README.md#cloud-ki-je-fall-freigeben) gelten trotzdem.
3. In der „Verwaltung" die private IP-Adresse eintragen, z. B. `http://192.168.1.50:11434/v1`.
   `localhost` wäre hier der Container selbst. Namen gelten als extern.

Zum Ausschalten `#` wieder eintragen und `docker compose up -d` ausführen. Danach mit
`docker network inspect fee-kanzlei_ki` prüfen, dass kein Container mehr darin ist.

### Lokale KI im selben Gerät

Ein kleines Sprachmodell läuft als eigener Dienst `ki` (llama.cpp) neben FEE-Agent. Es hat kein
Internet, keine Ports und ist nur für FEE-Agent erreichbar, unter der festen Adresse
`http://10.231.77.34:8080/v1` (mit eigenem `FEE_DOCKER_PRAEFIX` entsprechend). Die Adresse ist
privat und gilt deshalb als **lokal**: keine Cloud-Freigabe nötig, die Daten bleiben im Gerät.

Vorgabe ist **Ministral 3 3B Instruct** (Mistral AI, Dezember 2025, Lizenz **Apache-2.0**, also
auch kommerziell nutzbar; Datei Q4_K_M, 2,1 GB). Es spricht offiziell Deutsch.

1. Modell laden (einmal, etwa 2,1 GB aus dem Internet): `docker/ki-modell.sh`. Das Skript lädt
   eine fest eingetragene Datei von Hugging Face (fester Stand), prüft ihre SHA-256 und legt sie
   erst danach in das Volume `ki-modelle`. Eine vorhandene Datei prüft es nur und ersetzt sie nie.
2. In `.env` `COMPOSE_PROFILES=ki-lokal` eintragen, mit Paperless `COMPOSE_PROFILES=paperless,ki-lokal`.
3. `docker compose up -d --wait`.
4. „Verwaltung" → Lokales Modell → Anbieter „Lokale KI im selben Gerät (Docker)", dann
   „Verbindung testen" und „Speichern". In einer neuen Installation ist sie schon eingetragen.
5. Statusseite: Zeile „Lokale KI" zeigt „erreichbar" und den Modellnamen.

Ausschalten: `ki-lokal` aus `COMPOSE_PROFILES` entfernen, `docker compose up -d --remove-orphans`.
Das Modell bleibt im Volume. Ganz entfernen: `docker volume rm fee-kanzlei_ki-modelle`.

**Speicher und Tempo** (gemessen am 02.12.2026 auf dem Testgerät: Ryzen 3 5300U, 4 Kerne,
9 GB RAM, keine GPU, daneben lief eine zweite FEE-Agent-Installation):

| | Wert |
|---|---|
| Arbeitsspeicher des Dienstes | 2,9 GB bereit, höchstens 3,0 GB gemessen |
| Kurze Frage, Antwort in drei Sätzen (140 Tokens) | 15 Sekunden |
| Lesen: ein Fall mit 5300 Tokens (etwa 15 Seiten) | 130 Sekunden (40 Tokens/s) |
| Schreiben | 9 Tokens/s bei kurzem Text, nach langem Text nur noch 3 |
| Eine ganze Analyse (5 Schritte, geschätzt) | grob 10 bis 40 Minuten, je nach Länge des Falls |

Einstellbar in `.env` (siehe `.env.example`): `FEE_KI_SPEICHER` (Vorgabe 5g, für 8–16 GB RAM),
`FEE_KI_CPUS` (Vorgabe 4, ganze Zahl), `FEE_KI_KONTEXT` (8192 Tokens, etwa 25 Seiten; mehr kostet
etwa 0,9 GB je weitere 8192) und `FEE_KI_ANTWORT` (höchstens 1024 Tokens je Antwort). Es läuft
immer nur eine Anfrage, eine zweite Analyse wartet. FEE-Agent wartet lokal bis zu 30 Minuten je
Schritt. Ist ein Fall länger als der Kontext, bricht der Schritt mit einer Fehlermeldung ab
oder die Antwort endet vorzeitig.
„Verbindung testen" kann scheitern, solange eine Analyse läuft.

**Grenzen:** Ein Modell dieser Größe formuliert flüssig, macht aber deutlich mehr inhaltliche
Fehler als große Cloud-Modelle, verwechselt Normen und erfindet Einzelheiten. Es hat **keine
Rechtsdatenbank** und kein Wissen über aktuelle Rechtsprechung. Im Test nannte es für die
außerordentliche Kündigung eine erfundene Klagefrist von einer Woche („§ 7 KSchG"). Jedes
Ergebnis ist ein Entwurf, der vollständig geprüft werden muss.

**Anderes Modell** (eigene Verantwortung für Lizenz, Herkunft und Qualität): GGUF-Datei mit
Rechten 0444 in das Volume legen. Liegt sie im aktuellen Ordner:

```bash
docker run --rm --entrypoint install -v fee-kanzlei_ki-modelle:/modelle -v "$PWD":/neu:ro \
  "$(docker compose --profile ki-lokal config --images ki)" -m 444 /neu/DATEI.gguf /modelle/
```

Dann `FEE_KI_MODELL=DATEI.gguf` in `.env` und `docker compose up -d --wait`. Für die Kanzlei nur
Modelle mit einer Lizenz, die kommerzielle Nutzung erlaubt (z. B. Apache-2.0 oder MIT).
`docker/ki-modell.sh` lädt nur die Vorgabe.

Das Volume `ki-modelle` gehört **nicht** zur Gesamtsicherung, das Modell lässt sich neu laden.

## Update und Rückweg

Versionen sind fest: FEE-Agent durch die Git-Version, Paperless, Valkey und Caddy zusätzlich durch
Prüfsummen. **Nie auf `latest` umstellen.** Manche Pakete beim Bauen (Debian) haben keine feste
Version, ein späterer Bau kann also abweichen. Updates installiert FEE-Agent nie selbst.

1. Notiere die bisherige Version (`git rev-parse HEAD`) und hebe alte Abbilder vorerst auf.
2. Lies die Hinweise zur neuen Version, auch die von Paperless. Ändert sich die Version von
   Paperless, prüfe, ob es neue geplante Aufgaben gibt, und schalte sie in
   `docker-compose.probe.yml` ab (nicht nur die neun bekannten).
3. Direkt vor dem Update eine [Gesamtsicherung](SICHERUNG.md#11-gesamtsicherung-mit-docker) machen,
   **entschlüsseln und vollständig prüfen**. Größere Updates zuerst in einer Probe testen.
   Fehlt `docker/sichern.sh` in der alten Version noch, zuerst eine FEE-Sicherung machen und prüfen.
   Dort Paperless noch nicht mit echten Daten nutzen.
4. `git pull`, dann `docker compose build`, zuletzt `docker compose up -d --wait`. FEE-Agent passt
   seine Datenbank beim Start an. Auch Paperless macht das, aber **nicht umkehrbar**.
5. Prüfen: `docker compose ps`, Anmeldung, Adressen der Geräte, Statusseite, einige Fälle, Fristen
   und Dokumente. Bei Paperless „Verbindung testen", dann „Abgleich starten". Danach sofort eine
   neue Gesamtsicherung machen und prüfen.

**Zurück, nur FEE-Agent:** zuerst die Warnungen „Zurück zu einer älteren Version" in der
[README](../README.md) beachten. Dann `git checkout NOTIERTE-VERSION`, `docker compose build` und
`docker compose up -d --wait`. Die FEE-Datenbank bleibt auf dem neuen Stand, und die alte Version
kann damit weiterarbeiten. Das geht nur zu Versionen mit dieser Docker-Datei (ältere siehe
unten) und nur, wenn sich Paperless und Valkey dabei **nicht** ändern. Sieh vorher mit
`git diff NOTIERTE-VERSION -- docker-compose.yml docker/paperless` nach.

**Zurück nach einem Update von Paperless:** Hat es seine Datenbank schon angepasst, läuft ein
altes Abbild mit der neuen Datenbank **nicht verlässlich**. Der Weg zurück ist dann nur die
[Wiederherstellung](SICHERUNG.md#12-gesamtsicherung-prüfen-und-wiederherstellen) der geprüften
Gesamtsicherung von vor dem Update mit der alten Version in einer **neuen, leeren** Installation.
Dabei geht alles verloren, was danach dazukam. Entscheide deshalb schnell und sichere den aktuellen
Stand vorher. Die alte Installation anhalten, aber nicht löschen. Auch bei Valkey gibt es nur
diesen Weg verlässlich zurück. Das Update von und der Rückweg zu echten älteren Versionen sind
hier **nicht getestet** (folgt in Teil 5).

**⚠️ Nie `docker compose down -v` oder `docker volume prune` ausführen: Das kann alle Daten
löschen.** `docker compose down` ohne `-v` behält sie. Benenne das Projekt nicht um (`name:` in
der Compose-Datei, `-p`, `COMPOSE_PROJECT_NAME`): Sonst startet FEE-Agent mit leeren Volumes. Die alten
Daten liegen dann noch in den bisherigen Volumes.

## Umstieg von den alten Compose-Dateien

Die alte Installation bleibt vollständig erhalten. **In ihrem Ordner kein `git pull`
ausführen**, sonst fehlt dort `docker-compose.full.yml`. Ist das schon passiert, vor allem
anderen Hilfe holen. Laufende Container laufen weiter.

1. Sichern. Bei einer sehr alten Version lag die Datenbank noch im Container. Fehlt
   `data/config/feeagent.db`, im alten Ordner zuerst:
   ```bash
   docker compose stop fee-agent
   mkdir -p data/config
   docker compose cp fee-agent:/root/.config/fee-agent/. data/config/
   ls -l data/config/feeagent.db   # erst weitermachen, wenn die Datei da ist
   ```
2. Die alte Installation im alten Ordner anhalten, **nicht** löschen: `docker compose stop`. Bei
   der großen Datei gehört `-f docker-compose.full.yml` hinter `docker compose`. Prüfe mit
   `docker ps`, dass keiner der alten Container mehr läuft, auch kein Paperless (Port 8010).
3. Die neue Version in einen **anderen** Ordner herunterladen, Schritte 1 und 2 oben ausführen,
   aber noch **nicht starten**. Dann bauen und die Daten kopieren:
   ```bash
   docker compose build
   docker/altdaten.sh /pfad/zum/alten/ordner/data
   ```
   Das Skript liest den alten Ordner nur und bricht ab, wenn es schon Daten gibt. Endet es
   ohne „Fertig", FEE-Agent nicht starten und Hilfe holen.
4. Bei Schritt 3 oben weitermachen. Für alte Linux-Konten gilt
   [Konten und Passwörter](../README.md#konten-und-passwörter). Vergleiche Fälle, Fristen und
   Dokumente mit der alten Installation.

- **Adresse:** Statt `http://…:8765` gilt jetzt `https://<FEE_ADRESSE>`.
- **beA-Ordner und NAS** sind zunächst nicht eingebunden. `docker/installieren.sh` fragt
  nach beiden Ordnern. FEE-Agent läuft nicht mehr als root: Die Ordner müssen für Benutzer
  1000 les- und schreibbar sein, ohne `chmod 777`. Beim NAS stellst du das beim Einhängen ein.
- **Ollama** wird nicht übernommen. Trage deinen KI-Rechner neu ein (siehe oben).
- **Paperless 2.14.7 wird nicht aktualisiert.** Das neue Paperless 3 hat eigene, leere Volumes
  und rührt die alten Daten nie an. Binde die alten Ordner dort **nicht** ein. Laut
  offizieller Anleitung geht es nur von 2.20.15 auf Version 3: also erst sichern, auf 2.20.15
  aktualisieren und alles prüfen, danach nach der
  [offiziellen Anleitung](https://docs.paperless-ngx.com/migration-v3/) weitermachen. Das
  haben wir **nicht getestet**. Das alte Paperless lässt sich weiter getrennt betreiben, ist dann
  aber wie bisher unverschlüsselt über Port 8010 erreichbar.

**Zurück zur alten Installation:** zuerst die Warnungen in der README beachten, auch die zu
Linux-Konten. Im neuen Ordner `docker compose down` (**ohne** `-v`), im alten Ordner mit der
dort benutzten Compose-Datei `docker compose start` ausführen. Was seit dem Umstieg
dazukam, fehlt dort. **Nie beide gleichzeitig nutzen.**

## Fehlerhilfe

| Anzeige | Lösung |
|---|---|
| `FEE_ADRESSE` oder `FEE_TRUSTED_NETS` „is missing a value" | In `.env` eintragen |
| „bind source path does not exist" mit `geheimnisse` | `docker/einrichten.sh` ausführen |
| „Pool overlaps" oder „invalid pool request" | Das Docker-Netz gibt es schon. In `.env` `FEE_DOCKER_PRAEFIX` auf ein freies Netz setzen, z. B. `10.231.78`. `10.231.77` in dieser Anleitung gilt dann entsprechend |
| „port is already allocated" oder „address already in use" | `FEE_HTTPS_PORT` und `FEE_HTTP_PORT` ändern |
| „Netzwerk nicht erlaubt" | `docker compose logs fee-agent`: bei FEHLER die Netze korrigieren. Bei `10.231.77.1` siehe „Adressen der Geräte prüfen" |
| Leere weiße Seite | Die Adresse im Browser muss genau `FEE_ADRESSE` sein |
| Zertifikatswarnung | Nicht anmelden. CA und Fingerabdruck auf dem Gerät prüfen |
| Fehler 502, gerade läuft `docker/sichern.sh` | Abwarten. Danach laufen die Dienste wieder |
| Fehler 502 | `docker compose ps` und `docker compose logs fee-agent` ansehen |
| Ein großer Scan schlägt fehl | `FEE_TMP_GROESSE` erhöhen, wenn genug Arbeitsspeicher da ist |
| Paperless „lehnt den Zugang ab" oder „ist nicht eingerichtet" | `docker/paperless-verbinden.sh` ausführen |
| Bau von Paperless bricht bei `korrigieren.py` oder `saxonche` ab | Nicht umgehen, siehe [docker/paperless/README.md](../docker/paperless/README.md) |

Protokolle können IP-Adressen, Fallnamen und Portal-Links enthalten. Nicht ungeprüft weitergeben.
