# Automatische verschlüsselte Sicherung auf ein NAS

Es gibt drei Arten von Sicherungen:

| Sicherung | Enthält | Wann |
|---|---|---|
| Von Hand ([README](../README.md#sicherung-und-wiederherstellung)) | FEE-Agent: Datenbank und Fälle | „Sicherung erstellen" |
| Automatisch (Abschnitte 1 bis 10) | dasselbe, verschlüsselt auf dem NAS | täglich, ohne Unterbrechung |
| **Gesamtsicherung**, nur Docker (Abschnitte 11 bis 13) | **auch Paperless, Valkey, `geheimnisse/` und `.env`** als gemeinsamer Stand, verschlüsselt auf dem NAS | `docker/sichern.sh`, mit kurzem Stillstand |

Mit Docker und Paperless reicht die FEE-Sicherung allein nicht. Sie ergänzt die Gesamtsicherung.

**Automatisch** sichert FEE-Agent einmal am Tag Datenbank und Fälle (samt Archiv), verschlüsselt
sie und legt sie auf einem NAS ab. Auf diesem Rechner liegt **nur der öffentliche Schlüssel**. Entschlüsseln
kannst du nur mit dem privaten Schlüssel auf einem anderen Gerät, dem **Schlüsselgerät**.

Die Automatik ist aus, bis du alle Schritte erledigt hast. Sicherungen von Hand funktionieren
weiter wie bisher und bleiben auf diesem Rechner.

**Getestet** heißt: mit Wegwerfschlüsseln unter GnuPG 2.4.4 ausgeführt. **Nicht getestet** heißt:
bitte vorher prüfen. Besonders Einhängen, systemd und Docker hängen vom System ab. Ein echtes
NAS (CIFS oder NFS) wurde nicht getestet. Ersetze alles in GROSSBUCHSTABEN.

**Voraussetzungen:** GnuPG (`gpg`) auf beiden Geräten, auf dem Schlüsselgerät **Version 2.3 oder
neuer** (`gpg --version`). Ältere Versionen können das Verschlüsselungsformat neuerer Schlüssel
(AEAD) nicht lesen. Im Docker-Image ist `gpg` enthalten.

## 1. NAS einhängen (nicht getestet)

Richte auf dem NAS eine eigene Freigabe und ein eigenes Konto nur für diese Sicherung ein. Wenn
das NAS Schnappschüsse kann, die dieses Konto nicht löschen darf, schalte sie ein.

```bash
sudo mkdir /mnt/fee-sicherung
```

Das Passwort gehört in eine geschützte Datei, **nie** in dieses Repository:

```bash
sudo install -m 600 /dev/null /etc/fee-nas.cred
sudoedit /etc/fee-nas.cred
```

```
username=NAS-KONTO
password=NAS-PASSWORT
```

Füge **eine** dieser Zeilen in `/etc/fstab` ein (`sudoedit /etc/fstab`). `1000` ist die
Nummer des Kontos, unter dem FEE-Agent läuft (`id -u` und `id -g`).

Windows-Freigabe (CIFS, braucht `cifs-utils`):

```
//NAS-ADRESSE/FREIGABE /mnt/fee-sicherung cifs credentials=/etc/fee-nas.cred,uid=1000,gid=1000,file_mode=0600,dir_mode=0700,nosuid,nodev,noexec,nofail,_netdev 0 0
```

NFS (braucht `nfs-common`; die Zugriffsrechte regelt das NAS):

```
NAS-ADRESSE:/PFAD /mnt/fee-sicherung nfs4 nosuid,nodev,noexec,nofail,_netdev 0 0
```

- `nofail`: Der Rechner startet auch ohne NAS.
- `_netdev`: erst nach dem Netzwerk einhängen.

NFS überträgt ohne weitere Einrichtung unverschlüsselt. Die Sicherungen selbst sind
verschlüsselt, Anmeldung und Dateinamen nicht unbedingt. Nutze es nur im eigenen Netz.

```bash
sudo systemctl daemon-reload
sudo mount /mnt/fee-sicherung
findmnt /mnt/fee-sicherung
```

Der Pfad darf keine symbolischen Links enthalten und nicht im Fallordner liegen. Das NAS muss
ein anderes Dateisystem sein als Datenbank und Fälle. Eine zweite Partition oder ein
btrfs-Subvolume auf **derselben** Festplatte erkennt FEE-Agent nicht. Das schützt nicht,
wenn die Platte ausfällt.

## 2. Ziel für FEE-Agent festlegen (nicht getestet)

Der Ordner lässt sich nur so festlegen, nie in der Oberfläche. Bei einem systemd-Dienst
deines Benutzers (ersetze `DIENST` durch seinen Namen):

```bash
systemctl --user edit DIENST
```

```ini
[Service]
Environment=FEE_BACKUP_EXTERN=/mnt/fee-sicherung
```

```bash
systemctl --user restart DIENST
```

Ohne Dienst: `FEE_BACKUP_EXTERN=/mnt/fee-sicherung ./run.sh`.

**Docker:** `docker/installieren.sh` starten und den Ordner beim Sicherungsziel angeben, z. B.
`/mnt/fee-sicherung`. Alle anderen Fragen mit der Eingabetaste bestätigen.
Einen fehlenden Ordner legt Docker nicht an, der Start bricht dann ab. Hänge das NAS **vor** dem Container ein und erstelle den Container
nach jedem neuen Einhängen mit `docker compose up -d --force-recreate fee-agent` neu. Sonst
sieht er das NAS vielleicht nicht. Im Container läuft FEE-Agent als Benutzer 1000: Er muss auf
dem Ziel schreiben dürfen (beim Einhängen einstellen, nicht mit `chmod 777`). **Paperless, `.env`
und `geheimnisse/` sichert nur die Gesamtsicherung (Abschnitt 11). Caddys Zertifikate sichert
keine der drei.**

## 3. Schlüsselpaar auf dem Schlüsselgerät erzeugen

Nimm ein anderes, vertrauenswürdiges Gerät, **nicht** diesen Rechner und nicht das NAS.
Vergib ein starkes Passwort, z. B. sechs oder mehr zufällige Wörter.

```bash
gpg --quick-generate-key "FEE-Sicherung" default default 2y
gpg --fingerprint "FEE-Sicherung"
```

(Getestet, die Passwortabfrage selbst nicht.) `default default` ist wichtig, denn nur so
entsteht auch ein Schlüssel zum Verschlüsseln. `2y` heißt: Er läuft in zwei Jahren ab. Notiere
den vollständigen Fingerabdruck auf Papier. Er ersetzt unten `FINGERABDRUCK` (ohne
Leerzeichen).

Private Kopie und Widerrufszertifikat:

```bash
gpg --armor --output fee-privat.asc --export-secret-keys FINGERABDRUCK
gpg --armor --output fee-widerruf.asc --gen-revoke FINGERABDRUCK
```

(Export getestet. `--gen-revoke` fragt nach und ist nicht getestet. GnuPG legt beim Erzeugen
auch selbst eins unter `~/.gnupg/openpgp-revocs.d/` ab. Das Widerrufen damit ist getestet. Vor
dem Import den Doppelpunkt vor `-----BEGIN` entfernen.)

- Speichere `fee-privat.asc` auf **zwei** verschlüsselten Datenträgern und bewahre sie offline an
  verschiedenen Orten auf. Das Passwort gehört nicht dazu.
- Bewahre `fee-widerruf.asc` getrennt davon auf. Wer es hat, kann den Schlüssel widerrufen.
- Teste beide Kopien (siehe Abschnitt 7) und lösche danach die Dateien auf dem Gerät.
- **Ohne privaten Schlüssel und Passwort sind alle automatischen Sicherungen verloren.**
  Niemand kann sie wiederherstellen.

Öffentlicher Schlüssel (getestet):

```bash
gpg --armor --output fee-oeffentlich.asc --export FINGERABDRUCK
```

Nur `fee-oeffentlich.asc` kommt auf diesen Rechner. FEE-Agent lehnt private Schlüssel ab.

## 4. In FEE-Agent einrichten

„Verwaltung" → „Automatische Sicherung" → „Einrichtung":

1. **Ziel einrichten:** Das NAS muss eingehängt sein. FEE-Agent legt dort die Datei
   `.fee-agent-ziel` an und erkennt das Ziel daran wieder. Bitte nicht löschen.
2. **Öffentlicher Schlüssel:** Datei auswählen oder Text einfügen. Vergleiche den angezeigten
   Fingerabdruck **Zeichen für Zeichen** mit dem auf dem Schlüsselgerät, nicht mit einer E-Mail.
3. **Kontrollcode:** Code erzeugen, speichern und auf das Schlüsselgerät bringen. Dort
   entschlüsseln (getestet) und den Code in FEE-Agent eintippen. Er gilt 24 Stunden, mit fünf
   Versuchen.
   ```bash
   gpg --decrypt fee-kontrollcode.asc
   ```
4. **Einschalten.** Dann „Jetzt automatisch sichern" und das Ergebnis abwarten.

Wenn du den Schlüssel oder das Ziel änderst, schaltet sich die Automatik aus. Nach einem neuen
Schlüssel ist auch ein neuer Kontrollcode nötig.

**„Dieses Ziel hat schon eine Kennung":** FEE-Agent übernimmt nie eine fremde Kennung. Nur wenn
du sicher bist, dass keine andere Installation dieses Ziel nutzt, lösche `.fee-agent-ziel` von
Hand und richte das Ziel neu ein. Die alten Sicherungen bleiben liegen, aber FEE-Agent
verwaltet und löscht sie dann nicht mehr.

## 5. Was FEE-Agent macht

- **Zeitplan:** Alle 15 Minuten prüft FEE-Agent, ob die letzte erfolgreiche Sicherung mehr als
  24 Stunden her ist. Versäumte Sicherungen werden nachgeholt. Nach einem Fehler wartet er eine
  Stunde. Er muss dafür laufen und darf nur als **ein** Prozess laufen.
- **Warnung:** Admins sehen auf jeder Seite eine Warnung, wenn die letzte Sicherung
  fehlschlug, seit mehr als 48 Stunden keine gelang, die letzte in der Zukunft liegt oder der
  Schlüssel in weniger als 30 Tagen abläuft. Ist die Automatik aus, gibt es nur einen
  Hinweis in der Verwaltung.
- **Geprüft wird:** Vor dem Verschlüsseln wird die Sicherung vollständig entpackt. Alle Dateien,
  Prüfsummen, die Zahl der Datenbankeinträge und die Datenbank selbst müssen stimmen. Danach
  prüft FEE-Agent, dass sie nur für deinen Schlüssel verschlüsselt ist. Die Kopie auf dem NAS
  wird neu gelesen und verglichen. Trotz der Bitte um neue Daten kann sie aus einem
  Zwischenspeicher kommen.
- **Nicht geprüft wird**, ob sich die fertige Datei entschlüsseln und wiederherstellen lässt. Das
  geht nur auf dem Schlüsselgerät (Abschnitt 7).
- **Kein gemeinsamer Schnappschuss:** Zuerst wird die Datenbank kopiert, dann jede Datei. Was
  sich dazwischen ändert, kann erst in der nächsten Sicherung zusammenpassen. Ändert sich eine
  Datei beim Kopieren, versucht FEE-Agent es bis zu dreimal. Danach schlägt die Sicherung fehl.
  Das gilt auch, wenn dabei ganze Fälle angelegt oder verschoben werden. Nicht lesbare Ordner
  und Sonderdateien sind immer Fehler. Symbolische Links werden nicht gesichert.
- **Speicher:** Auf dem Rechner wird vorübergehend etwas mehr als das Doppelte der Datenmenge
  gebraucht. Unverschlüsselte Zwischendateien liegen dabei in `sicherung-arbeit` neben der
  Datenbank, nie auf dem NAS, und werden danach gelöscht. Auf SSDs können Reste
  bleiben. Dagegen hilft eine verschlüsselte Festplatte.
- **Ohne NAS** gibt es keine automatische Sicherung, auch keine lokale als Ersatz. Hängt das NAS,
  laufen die Oberfläche und Sicherungen von Hand weiter. Die automatische Sicherung wartet.
- **Löschen während einer Sicherung:** Solange FEE-Agent die Sicherung auf dem Rechner erstellt
  (nicht beim Kopieren auf das NAS), lassen sich Fälle nicht endgültig löschen.

### Aufbewahrung

Nach jeder erfolgreichen automatischen Sicherung löscht FEE-Agent automatische Sicherungen,
die älter als **30 Tage** sind. Die **drei neuesten guten** bleiben immer. Vor dem Löschen liest
und prüft er diese drei. Stimmt eine nicht, löscht er nichts und warnt.

**Fehlt zu einem Fall der Ordner**, z. B. weil ein Datenträger nicht eingehängt ist, sichert FEE-Agent
weiter, warnt Admins auf jeder Seite und löscht **keine** alten Sicherungen, bis das geklärt ist.

- Er löscht nur Dateien, die in der Datenbank stehen, auf diesem Ziel liegen und unverändert
  sind. Sicherungen von Hand und unbekannte Dateien löscht er nie.
- Das Alter ergibt sich aus den Abständen zwischen den Sicherungen, nicht aus der Uhrzeit
  allein. Pausen von mehr als 72 Stunden zählen nicht mit. Eine weit verstellte Uhr kann gute
  Sicherungen deshalb nicht löschen. Kleinere Uhrensprünge können das Alter um bis zu 72 Stunden
  verfälschen. Nach Pausen bleiben Sicherungen länger als 30 Tage, **30 Tage sind also keine
  zugesicherte Höchstdauer.**

### Gelöschte Fälle

Ein endgültig gelöschter Fall kann noch in älteren Sicherungen stehen. FEE-Agent ändert diese
nicht nachträglich und führt keine Liste gelöschter Fälle. Er merkt sich nur den Zeitpunkt der
letzten Löschung und die Nummer der letzten Sicherung davor. Solange erfasste Sicherungen
aus der Zeit davor existieren, steht in der Verwaltung **„Löschung in Sicherungen noch offen"**.

Nicht erfasst werden Sicherungen von Hand, Offline-Kopien, NAS-Schnappschüsse, andere Kopien
und Sicherungen, die nach einer Wiederherstellung nicht mehr in der Datenbank stehen. Eine
Datei, die auf dem NAS schon fehlte, gilt beim Aufräumen als gelöscht. Sie kann aber auch
verschoben worden sein. Nach einem Wechsel des Ziels musst du alte Dateien dort selbst löschen.
Der Hinweis bleibt dann bestehen.

## 6. Zusätzlich eine Offline-Kopie

Kopiere regelmäßig eine Sicherung auf einen Datenträger, der sonst nicht angeschlossen ist.
Dagegen kann das NAS allein nicht schützen:

- Ist dieser Rechner **übernommen**, kann der Angreifer die laufenden Daten lesen, falsche
  Sicherungen erstellen und vorhandene auf dem NAS löschen. Alte Sicherungen entschlüsseln
  kann er nur mit dem privaten Schlüssel und dessen Passwort.
- **Wer auf das NAS schreiben darf**, kann Dateien löschen oder ersetzen. FEE-Agent bemerkt
  das nur, wenn er die Dateien wieder liest. Das geschieht vor allem beim Aufräumen.
- **Kein Herkunftsnachweis:** Die Sicherungen sind nicht signiert. Jeder mit dem öffentlichen
  Schlüssel kann eine passende Datei erstellen. Auch eine bestandene Prüfung beweist nicht, dass
  sie von diesem Rechner stammt.

**Bei der Docker-Installation einmal pro Woche**, Datenträger einstecken und im Ordner von FEE-Agent:

```bash
docker/offline-kopie.sh /mnt/fee-sicherung /media/usb-sicherung
```

Das Skript kopiert die neueste Gesamtsicherung vom NAS, vergleicht die Kopie und ersetzt oder
löscht nie eine vorhandene Datei. Alte Kopien auf dem Datenträger löschst du selbst. Danach den
Datenträger auswerfen, abziehen und getrennt aufbewahren. Die Statusseite zeigt das Alter der letzten
geprüften Offline-Kopie und wird nach 7 Tagen rot. Der Vergleich kann aus dem Zwischenspeicher dieses
Rechners kommen. Entschlüsseln und prüfen lässt sich die Kopie nur auf dem Schlüsselgerät (Abschnitt 12).

## 7. Jedes Vierteljahr: vollständige Probe auf dem Schlüsselgerät

Das Schlüsselgerät braucht Python 3.11 oder neuer und einen vertrauenswürdigen FEE-Agent-Ordner
passend zur Version der Sicherung. FastAPI ist nicht nötig. Kopiere die neueste Sicherung in einen
privaten Ordner und entschlüssele sie dort:

```bash
umask 077
mkdir probe
cd probe
gpg --output sicherung.zip --decrypt /PFAD/fee-auto-….zip.gpg
cd /PFAD/ZU/FEE-Agent
python3 -m feeagent.sicherung --pruefen /PFAD/ZU/probe/sicherung.zip
```

(Entschlüsseln und `--pruefen` getestet, Letzteres auch ohne FastAPI.) Erwartet:
„Prüfung bestanden" mit dem richtigen Datum und einer plausiblen Anzahl von Dateien. Der Befehl
entpackt die Daten vorübergehend neben der ZIP-Datei. Er verändert weder eine Datenbank noch
Einstellungen oder Fälle.

Stelle danach Datenbank und Fälle in einem leeren Testordner wieder her, öffne ein paar Dokumente
und lösche anschließend alles Unverschlüsselte. Beim Test **`FEE_BACKUP_EXTERN` nicht
setzen**. Sonst könnte die Testkopie selbst auf dem NAS sichern und aufräumen. Verwende außerdem
andere Ports und `FEE_BIND=127.0.0.1` (nicht getestet, mit eigenen Pfaden):

```bash
FEE_BIND=127.0.0.1 FEE_AGENT_PORT=8899 FEE_DB_PATH=/TEST/feeagent.db FEE_MANDATE_DIR=/TEST/mandate ./run.sh
```

Teste dabei abwechselnd auch die Kopien des privaten Schlüssels mit einem leeren
Schlüsselbund. Der Pfad zu `GNUPGHOME` muss kurz sein (Import und Entschlüsseln getestet, die
Passwortabfrage nicht):

```bash
export GNUPGHOME=$(mktemp -d)
gpg --import fee-privat.asc
gpg --output /dev/null --decrypt /PFAD/fee-auto-….zip.gpg
gpgconf --kill all
```

Lösche den temporären Ordner danach und schließe das Terminal. Notiere Datum und Ergebnis.

## 8. Im Notfall

Zum Ausdrucken: [NOTFALLPLAN.md](NOTFALLPLAN.md). Die folgenden Schritte gelten für die
FEE-Sicherung. Für eine Gesamtsicherung gilt ab Schritt 3 stattdessen Abschnitt 12.

1. Ruhe bewahren, **nichts auf dem NAS löschen**. Bei Verdacht auf einen Angriff Rechner und NAS
   vom Netz trennen und fachliche Hilfe holen.
2. Kopiere die Sicherung und arbeite nur mit der Kopie. Nimm bei einem Angriff eine von
   davor, möglichst eine Offline-Kopie.
3. Entschlüssele und prüfe sie auf dem Schlüsselgerät (Abschnitt 7).
4. Stelle sie auf einem sauberen Rechner wieder her, wie in der README unter „Sicherung
   und Wiederherstellung" beschrieben. Setze `FEE_BACKUP_EXTERN` dabei **noch nicht**.
5. **Gelöschte Fälle können wieder da sein.** Lösche sie vor der Nutzung erneut. Alle
   Cloud-Freigaben sind widerrufen. Prüfe auch den Datenschutzhinweis.
   **Konten, Rollen und Passwörter gelten wieder wie in der Sicherung.** Prüfe alle Konten und setze
   Passwörter zurück (README, „Konten und Passwörter"), nach einem Angriff alle.
6. Die Automatik ist nach dem Wiederherstellen aus. **Ausnahme:** reine Dateikopien der Datenbank
   und Sicherungen, die eine ältere Version erstellt hat (Abschnitt 10). Dort zuerst ausschalten
   und alle Cloud-Freigaben prüfen. Prüfe Schlüssel und Ziel. Setze erst dann `FEE_BACKUP_EXTERN`,
   starte neu und schalte sie wieder ein. Neuere Sicherungen auf dem
   NAS kennt die wiederhergestellte Datenbank nicht. FEE-Agent zählt sie nach der nächsten
   Sicherung, löscht sie aber nie. Darum musst du dich selbst kümmern.
7. Waren Rechner oder Schlüssel betroffen, ersetze Schlüssel und Passwörter (auch fürs NAS) und
   lass Meldepflichten rechtlich prüfen.

## 9. Schlüssel verlängern oder ersetzen

**Verlängern** auf dem Schlüsselgerät, rechtzeitig vor Ablauf (getestet, ohne Passwortabfrage):

```bash
gpg --quick-set-expire FINGERABDRUCK 2y
gpg --quick-set-expire FINGERABDRUCK 2y '*'
gpg --armor --output fee-oeffentlich-neu.asc --export FINGERABDRUCK
```

Der zweite Befehl verlängert auch den Schlüssel zum Verschlüsseln. Füge dann den neuen
öffentlichen Schlüssel in FEE-Agent ein (der Fingerabdruck bleibt gleich), bestätige den
Kontrollcode und schalte die Automatik wieder ein. Sichere auch den verlängerten
privaten Schlüssel neu.

**Ersetzen:** Erzeuge ein neues Paar (Abschnitt 3) und richte es ein (Abschnitt 4, Schritte 2
bis 4). **Hebe den alten privaten Schlüssel samt Passwort auf**, solange es Sicherungen
dafür gibt. Der neue kann alte Sicherungen nicht entschlüsseln. Ein Widerruf schützt alte
Sicherungen nicht, wenn jemand den alten Schlüssel und das Passwort schon hat.

## 10. Zurück zu einer älteren Version

**Schalte die Automatik vorher aus und widerrufe alle Cloud-Freigaben** (README, „Zurück zu einer
älteren Version"). Ältere Versionen übernehmen beides unverändert in ihre Sicherungen. Stellst du
so eine Sicherung mit dieser Version wieder her, könnte sie sonst auf das echte NAS sichern und
dort aufräumen. Entferne deshalb vor dem Start `FEE_BACKUP_EXTERN`.

Ältere Versionen kennen die Automatik nicht. **Sie endet dann ohne jede Warnung.** Sichere
deshalb vorher und danach regelmäßig von Hand. Ältere Versionen merken sich auch keine
gelöschten Fälle für den Hinweis „Löschung in Sicherungen noch offen". Nach der Rückkehr zu
dieser Version läuft die Automatik weiter, wenn sie vorher eingeschaltet war.

**Paperless:** Ab der Version mit Paperless-Anbindung ist Paperless in jeder Sicherung angehalten
(siehe [README](../README.md#paperless-und-e-rechnungen)). Das gilt nicht für reine Dateikopien
der Datenbank und nicht für Sicherungen, die eine ältere Version nach einer Rückkehr erstellt.
Stellst du eine solche mit der neuen Version wieder her, zuerst den Zugang
`geheimnisse/fee-agent/paperless.json` beiseitelegen, erst danach FEE-Agent starten und die Übergabe
ausschalten. **Mit dem Zugang laufen auch offene Löschaufträge sofort weiter.** Bei einer Probe
darf der Zugang nie vorhanden sein.

## 11. Gesamtsicherung mit Docker

`docker/sichern.sh` sichert alles gemeinsam, während die Dienste stillstehen. FEE-Agent bekommt
dafür keinen Zugriff auf Docker.

**Enthalten:** die Volumes `fee-daten` (Datenbank samt WAL, Fälle, Archiv, Kanzleirechnungen und
lokale Sicherungen von Hand), `paperless-daten`, `paperless-dokumente` und `valkey-daten`, dazu
`geheimnisse/` und `.env`. Rechte und Eigentümer bleiben erhalten. Ein Verzeichnis im
verschlüsselten Archiv nennt Formatversion, Programmversion, Abbilder und alle Prüfsummen.

**Nicht enthalten:**

- **Caddy samt privatem CA-Schlüssel.** Mit ihm könnte sich jemand gegenüber allen
  Kanzleigeräten als jede beliebige Website ausgeben. Deshalb liegt er nie auf dem NAS.
  **Folge:** Auf einem neuen Gerät entsteht eine neue CA. Sie muss auf alle Geräte, und die alte
  muss dort **entfernt** werden ([Anleitung](INSTALLATION.md#zertifikat-auf-den-geräten-einrichten)).
  Eigene Zertifikate (`caddy-daten/eigen`) selbst getrennt und geschützt aufbewahren.
- Eigene Änderungen an `docker-compose.yml`, der beA-Ordner und andere eingebundene Ordner,
  symbolische Links, ACLs und andere Zusatzattribute, SQLite-Hilfsdateien (`-shm`), der
  Arbeitsordner `sicherung-arbeit`, Reste gelöschter Fälle und der Zeitpunkt für die Statusseite.
- Die Abbilder. Sie werden aus dem Quelltext neu gebaut und brauchen dafür meist Internet.
- Das Modell der [lokalen KI](INSTALLATION.md#lokale-ki-im-selben-gerät) (Volume `ki-modelle`).
  Nach einer Wiederherstellung mit `docker/ki-modell.sh` neu laden. Ein schon vorhandenes
  Modell-Volume stört die Wiederherstellung nicht.

**⚠️ Das Archiv enthält alle Daten und Geheimnisse der Kanzlei.** Wer den privaten Schlüssel und
sein Passwort hat, kann alles lesen.

### Einrichten

1. NAS einhängen (Abschnitt 1) und Schlüssel in FEE-Agent bestätigen (Abschnitt 3 und in
   Abschnitt 4 nur die Schritte 2 und 3). Die Automatik darf ausgeschaltet bleiben. Das Ziel muss
   für Benutzer 1000 beschreibbar sein.
2. Prüfe mit `findmnt /mnt/fee-sicherung`, dass das NAS eingehängt ist. Lege **erst dann** einmalig
   auf dem NAS diese leere Datei an. Daran erkennt das Skript, dass es wirklich eingehängt ist:
   ```bash
   touch /mnt/fee-sicherung/.fee-gesamtsicherung
   ```

### Sichern

Im Ordner von FEE-Agent, mit `sudo`, wenn auch `einrichten.sh` es verlangte:

```bash
docker/sichern.sh /mnt/fee-sicherung
```

1. **Dienste laufen noch:** Ziel, freier Speicher und Schlüssel werden geprüft. Bei einem Fehler
   bleibt alles unverändert. Hängt das NAS, hält das Skript keinen Dienst an.
2. **Stillstand:** Zuerst stoppt FEE-Agent, damit nichts Neues gesendet wird. Dann wartet das
   Skript höchstens 15 Minuten, bis Paperless nichts mehr bearbeitet (ändern z. B. mit
   `FEE_SICHERN_WARTEN_S=1800` vor dem Befehl, bei `sudo` dahinter). Erst danach stoppen
   Paperless und Valkey. Beide Datenbanken und die Warteschlange werden geprüft. Das Archiv geht
   direkt an gpg. **Unverschlüsselt kommt dabei nichts auf die Platte.** Auslagerungsspeicher
   (Swap) kann Teile des Arbeitsspeichers enthalten, dagegen hilft eine verschlüsselte Festplatte.
   Lokal liegt nur kurz die verschlüsselte Datei.
3. **Dienste laufen wieder:** Das Skript prüft, dass die Datei nur für deinen Schlüssel
   verschlüsselt ist. Dann kopiert es sie auf das NAS, liest sie dort neu, vergleicht sie und gibt
   ihr erst danach den endgültigen Namen. Es ersetzt nie eine vorhandene Datei.

Danach laufen genau die Dienste, die vorher liefen, auch bei Fehlern, Strg+C oder SIGTERM.
Caddy läuft die ganze Zeit. Im Browser erscheint währenddessen Fehler 502. Eine gerade laufende
automatische FEE-Sicherung oder KI-Analyse wird abgebrochen.

| Rückgabe | Bedeutung |
|---|---|
| 0 | gesichert |
| 1 | nicht gesichert |
| 2 | **Ein Dienst läuft danach nicht richtig, sofort nachsehen.** „Gesichert:" in der Ausgabe heißt, dass die Sicherung trotzdem gelungen ist |
| 129, 130, 141, 143 | abgebrochen |

**⚠️ Nach Stromausfall, Neustart oder `kill -9` während der Sicherung bleiben die Dienste aus.**
Starte sie dann mit `docker compose up -d --wait`, wenn sie vorher alle liefen. Verschlüsselte
Reste in `.gesamtsicherung/` löscht der nächste Lauf. Auf dem NAS kann eine Datei liegen, deren
Name mit einem Punkt beginnt und auf `.part` endet. Sie ist unvollständig. Lösche sie von Hand,
aber erst, wenn kein Lauf mehr aktiv ist.

**„Es ist nicht sicher, dass Paperless fertig ist" oder „In Valkey warten noch Aufgaben":** Das
Skript fragt Valkey und den Worker von Paperless, nicht die Paperless-Datenbank. Nach einem
Absturz steht die gerade bearbeitete Aufgabe dort dauerhaft als offen. Das verhindert keine
Sicherung. Reservierte Aufgaben laufen dagegen später wirklich noch, im Test nach etwa einer
Stunde. So lange bricht die Sicherung ab. Lass Paperless so lange laufen und versuche es
erneut. Bleibt der Fehler, sieh dir `docker compose ps` und `docker compose logs paperless` an.

### Aufbewahren und aufräumen

Nach jeder gelungenen Gesamtsicherung löscht `sichern.sh` auf dem Ziel Gesamtsicherungen, die
älter als **90 Tage** sind. Die **drei neuesten** bleiben immer, auch wenn sie älter sind, z. B. nach
einer langen Pause. Eine andere Dauer: `FEE_GESAMT_TAGE=180` vor den Befehl, bei `sudo` dahinter
(in der systemd-Vorlage als `Environment=FEE_GESAMT_TAGE=180`).

- Gelöscht werden nur normale Dateien mit genau dem Namen, den `sichern.sh` vergibt
  (`fee-gesamt-JJJJMMTT-hhmmss-xxxxxxxx.tar.gpg`). Unfertige `.part`-Dateien, Offline-Kopien und
  alles andere bleiben.
- Das Alter kommt aus dem Namen und der Uhr dieses Rechners. Steht die Uhr weit vor, löscht es zu viel,
  aber nie die drei neuesten.
- Klappt das Löschen nicht, ist die Sicherung trotzdem gelungen. Die Statusseite zeigt dann
  „Mit Fehler“. Schnappschüsse und den Papierkorb des NAS musst du selbst aufräumen.
- Prüfe regelmäßig den freien Platz und den Stand auf der Statusseite. Entschlüssele und prüfe
  regelmäßig die neueste Sicherung (Abschnitt 12).

**Gelöschte Fälle stehen weiter in allen älteren Gesamtsicherungen und ihren Kopien**, auch in
Paperless. Der Hinweis „Löschung in Sicherungen noch offen" zählt Gesamtsicherungen **nicht** mit.

### Regelmäßig mit systemd (nur Vorlage, nicht getestet)

FEE-Agent richtet nichts davon ein. Ersetze die Pfade. `KillMode=mixed` sendet SIGTERM zuerst
nur an das Skript, damit es die Dienste wieder starten kann. Der Timer holt verpasste Läufe nach.

`/etc/systemd/system/fee-gesamtsicherung.service`:

```ini
[Unit]
Description=FEE-Agent Gesamtsicherung
Requires=docker.service
After=docker.service
RequiresMountsFor=/mnt/fee-sicherung

[Service]
Type=oneshot
ExecStart=/PFAD/ZU/fee-agent/docker/sichern.sh /mnt/fee-sicherung
KillMode=mixed
TimeoutStartSec=infinity
TimeoutStopSec=15min
```

`/etc/systemd/system/fee-gesamtsicherung.timer`:

```ini
[Unit]
Description=FEE-Agent Gesamtsicherung nachts

[Timer]
OnCalendar=*-*-* 02:30
Persistent=true

[Install]
WantedBy=timers.target
```

Danach mit `sudo systemctl daemon-reload` und `sudo systemctl enable --now
fee-gesamtsicherung.timer` einschalten und die ersten Läufe mit
`journalctl -u fee-gesamtsicherung` prüfen. Die **Statusseite** zeigt die letzte gelungene
Gesamtsicherung (rot nach 2 Tagen), einen späteren Lauf mit Fehler und die letzte Offline-Kopie.
Eine E-Mail oder andere Nachricht verschickt FEE-Agent nicht: Sieh regelmäßig nach, oder richte selbst
eine Benachrichtigung ein. Startet der Timer gar nicht, steht dort nur das wachsende Alter.

## 12. Gesamtsicherung prüfen und wiederherstellen

`docker/wiederherstellen.sh` arbeitet **nur in einer leeren Installation**. Es bricht ab,
sobald es Container oder Volumes des Projekts, Inhalt in `geheimnisse/` oder
`.env.aus-sicherung` findet. Es überschreibt und löscht nie vorhandene Daten.

### Entschlüsseln und prüfen (auf dem Schlüsselgerät)

Arbeite wie in Abschnitt 7 mit einer Kopie in einem privaten Ordner:

```bash
umask 077
gpg --output fee-gesamt.tar --decrypt /PFAD/fee-gesamt-….tar.gpg
cd /PFAD/ZU/FEE-Agent
python3 -m feeagent.gesamtsicherung pruefen /PFAD/ZU/fee-gesamt.tar
```

Geprüft werden alle Namen, Dateiarten, Rechte und Prüfsummen und beide Datenbanken. Dafür liegen
diese kurz unverschlüsselt neben der Datei. Die Ausgabe nennt auch die **Programmversion** der
Sicherung. **Es gibt keinen Herkunftsnachweis** (Abschnitt 6): Auch jemand anderes mit dem
öffentlichen Schlüssel kann ein gültiges Archiv bauen. Nutze nur Sicherungen aus sicherer Quelle.

`fee-gesamt.tar` enthält alles **unverschlüsselt**, auch die Geheimnisse. Übertrage es nur auf
einem verschlüsselten Datenträger und lösche danach alle Kopien. Auf SSDs können Reste bleiben.

### Probe (Vorgabe)

Am besten auf einem **getrennten Gerät**, sonst in einem eigenen Ordner mit der Version der
Sicherung (eine Version mit `-geaendert` hatte lokale Änderungen, dann den passenden Stand selbst
klären). Hier **nicht** `einrichten.sh` ausführen:

```bash
git clone https://github.com/b3nb0x/FEE-Agent.git fee-probe
cd fee-probe
git checkout VERSION
docker/wiederherstellen.sh /PFAD/ZU/fee-gesamt.tar
```

Der erste Aufruf legt eine sichere `.env` an. Fehlt noch das Abbild, bricht er danach ab. Dann
`docker compose build` ausführen und den Befehl wiederholen. Ist Port oder Netz belegt, trage in
`.env` vor dem Start andere Werte ein. Enthält die Sicherung kein Paperless, setze vor
`COMPOSE_PROFILES=paperless` ein `#`. Nach „Wiederhergestellt":

```bash
docker compose up -d --wait
```

Öffne auf diesem Gerät `https://localhost:18443`. Auch hier erst die neue CA einrichten und den
Fingerabdruck vergleichen. **Die Probe sendet und löscht nie von selbst**, auch nach einem
Neustart nicht:

- Sie hat ein eigenes Projekt, eigene Volumes und ein eigenes Netz und ist nur über `127.0.0.1`
  erreichbar. Das Skript prüft die Werte, die Compose wirklich benutzt.
- FEE-Agent ist angehalten, und `docker-compose.probe.yml` entfernt Paperless-Adresse, Zugang
  und Sicherungsziel. `geheimnisse/fee-agent/` bleibt leer. Selbst eine FEE-Datenbank mit
  eingeschalteter Übergabe und offenen Aufträgen sendet und löscht nichts.
- Paperless 3.5.1 kennt neun geplante Aufgaben. In der Probe sind alle aus: E-Mail-Abruf, Training,
  Index, Prüfung der Dateien, **Papierkorb leeren** (sonst täglich für Dokumente, die dort seit mehr
  als 30 Tagen liegen), **Workflows nach Zeitplan**, KI-Index, **abgelaufene Freigabepakete löschen**
  und alte Sitzungen löschen. Bei einer anderen Version zuerst prüfen, ob neue dazukamen.
- Valkey startet leer. Wartende Aufgaben laufen so nicht los.
- **Vor jedem `docker compose` im Probeordner** muss `env | grep -E '^(COMPOSE_|FEE_)'` leer sein
  (`unset NAME`). Werte aus der Shell gehen vor `.env`, sonst fehlt der Schutz, oder der Befehl
  trifft ein anderes Projekt. Rufe alle Befehle gleich auf, immer mit oder immer ohne `sudo`.
  `wiederherstellen.sh` prüft das, spätere Befehle nicht. `sichern.sh` verweigert eine Probe.

Auch in der Probe **nichts von Hand löschen, nicht „Fortsetzen" und nie
`paperless-verbinden.sh` ausführen**. `docker-compose.probe.yml` nie aus `.env` entfernen.

Vergleiche Fälle, Fristen, einige Dokumente und die Kanzleirechnungen mit dem Original. Paperless
hat in der Probe keine Oberfläche. Vergleiche diese Zahl mit dem Original. Zwischen Sicherung und
Vergleich darf sich dort nichts geändert haben:

```bash
docker compose exec -T -w /usr/src/paperless/src paperless /command/with-contenv \
  python3 manage.py shell -c "from documents.models import Document; print(Document.objects.count())"
```

Danach **nur im Probeordner** `docker compose down` ausführen und die Volumes der Probe einzeln mit
vollem Namen löschen. Sieh sie vorher mit `docker volume ls` nach. Sie beginnen mit dem Namen aus
`COMPOSE_PROJECT_NAME` in `.env`, z. B. `fee-probe_`. **Nie `down -v` oder `prune`.** Zum Schluss den
Probeordner und das unverschlüsselte Archiv löschen.

### Ernstfall

Zuerst eine Probe und ein sauberes Gerät. Die alte Installation muss aus sein und vom Netz
getrennt bleiben.

1. Wie in der [Installation](INSTALLATION.md#installieren) herunterladen und `VERSION` auschecken.
   **Nicht `einrichten.sh` ausführen.** Stattdessen `cp .env.example .env` ausführen und die Werte
   für **dieses** Gerät eintragen. Die alten Werte gelten nie von selbst, sondern stehen danach nur
   zum Nachlesen in `.env.aus-sicherung`. Prüfe vor allem `FEE_ADRESSE`, `FEE_TRUSTED_NETS`,
   `FEE_LAN_IP`, `FEE_DOCKER_PRAEFIX` und `COMPOSE_PROFILES`. `FEE_BACKUP_EXTERN` noch **nicht** setzen.
2. Bauen und wiederherstellen:
   ```bash
   docker compose build
   docker/wiederherstellen.sh --ernstfall /PFAD/ZU/fee-gesamt.tar
   docker compose up -d --wait
   ```
3. **Neue CA auf alle Geräte, alte überall entfernen**, erst danach anmelden. Adressen der Geräte
   prüfen ([Pflicht](INSTALLATION.md#adressen-der-geräte-prüfen-pflicht)).
4. Konten, Passwörter, Portal-Links und Datenschutzhinweis prüfen und gelöschte Fälle erneut
   löschen (Abschnitt 8, Schritt 5). Alle Cloud-Freigaben sind widerrufen.
5. In der „Verwaltung" unter Paperless: „Abgleich starten" und das Ergebnis abwarten. Er ändert in
   Paperless nichts. Er zeigt fehlende, abweichende und nicht zugeordnete Kopien. Offene
   Löschaufträge stehen daneben. **Erst wenn alles geklärt ist, „Fortsetzen"** (dann laufen die
   Löschaufträge) und zuletzt die Übergabe einschalten. Erledigte Löschaufträge bleiben
   gespeichert. Taucht ihre Kopie wieder auf, öffnet der Abgleich sie erneut, und sie wird nach
   „Fortsetzen" gelöscht. Danach zum Prüfen noch einmal abgleichen. Kopien, die FEE-Agent
   wiederfindet, sendet er nicht doppelt.
6. Danach die Automatik und `FEE_BACKUP_EXTERN` neu einrichten (Abschnitt 8, Schritt 6) und
   gleich eine neue Gesamtsicherung erstellen. Die Statusseite zeigt bis dahin „Keine bekannt".

Der Paperless-Nutzer behält Nummer, Anlagedatum und Zugang, deshalb passt die Kennung weiter.
**Im Ernstfall leert Paperless seinen Papierkorb wieder selbst**, normalerweise täglich für
Dokumente, die seit mehr als 30 Tagen dort liegen. Das kann schon **vor** dem „Fortsetzen"
geschehen. Braucht ihr ein Dokument aus dem Papierkorb, klärt das vorher in der Probe. Auch
geplante Workflows laufen im Ernstfall. Nach einem Angriff alle Passwörter und Geheimnisse ersetzen
(fachliche Hilfe holen).

### Wenn die Wiederherstellung abbricht

Vor „Die Daten werden entpackt" gibt es noch keine Daten in Volumes. Eine neue `.env` für die Probe
und, nach einem harten Abbruch, unverschlüsselte Reste in `.gesamtsicherung/` können bleiben.

Danach gehören alle neuen Volumes root und sind gesperrt. Ihr Zugang wird erst ganz am Ende, nach
allen Prüfungen, freigegeben. **So kann kein halber Stand starten. Trotzdem nichts starten und
nicht `einrichten.sh` ausführen.** So beginnst du neu:

1. Mit `docker ps` prüfen, dass kein Hilfscontainer namens `…-gesamtsicherung-…` mehr läuft.
2. Nur die Volumes löschen, die das Skript am Ende nennt. Ohne diese Ausgabe, z. B. nach einem
   Stromausfall, zuerst `docker volume ls` ansehen und nur die Volumes **dieses** Projekts löschen.
   Nur entfernen, wenn es sicher dieses neue, noch nie gestartete Projekt ist. Im Zweifel einen
   neuen Ordner mit einem **neuen** `COMPOSE_PROJECT_NAME` nehmen (den behältst du dann).
3. Nennt das Skript auch `geheimnisse` und `.env.aus-sicherung`, dann auch diese entfernen.
   `.gesamtsicherung/` leert der nächste Lauf. Gibt es keinen, lösche den Ordner von Hand: Er kann
   nach einem harten Abbruch **unverschlüsselte Geheimnisse und Datenbanken** enthalten.
4. Den Befehl neu starten.

**So läuft der Schutz:** In jedem Archiv ist die FEE-Datenbank noch so, wie sie war. Beim Sichern
wird sie nicht kopiert und nicht verändert, so braucht es keinen unverschlüsselten Zwischenstand.
**Angehalten wird sie immer beim Wiederherstellen**, vor der Freigabe, auch bei älteren Datenbanken
und mit derselben Funktion wie bei der FEE-Sicherung. Danach wird nachgelesen, ob es wirkt. **Deshalb
eine Gesamtsicherung nie von Hand in eine Installation entpacken.**

## 13. Getestet und nicht getestet

**Getestet** auf einem Linux-PC mit Docker 29.10, Compose 5.8, GnuPG 2.4.4, Paperless 3.5.1 und
wenigen erfundenen Dokumenten:

- Sichern während laufender Übergaben, nach `docker kill`, ohne Paperless und mit schon
  gestoppten Diensten. Abbruch mit Strg+C und SIGTERM vor und nach dem Anhalten, beim
  Verschlüsseln und beim Kopieren, außerdem Zeitüberschreitung, fehlgeschlagener Neustart,
  zwei Läufe gleichzeitig, fehlendes Ziel sowie fehlender, unbestätigter und abgelaufener Schlüssel.
- Entschlüsseln, Probe und Ernstfall. Alle Dateien samt Prüfsummen, Rechten, Eigentümern und
  Zeiten waren gleich. In der FEE-Datenbank änderten sich nur die gewollten Einstellungen.
  Nutzer, Anlagedatum, Kennung und Zahl der Dokumente in Paperless blieben gleich.
- In der Probe wurde auch mit erzwungener Übergabe, offenen Aufträgen, altem Papierkorb und
  Neustart nichts gesendet oder gelöscht. Im Ernstfall geschah vor „Fortsetzen" nichts, danach
  entstanden keine doppelten Kopien.
- Beschädigte und bösartige Archive, vorhandene Daten und ein Abbruch beim Entpacken mit SIGTERM
  und SIGKILL.
- **Stillstand bei wenigen MB:** rund 1 Minute mit ruhigem Paperless, mit laufenden Übergaben fast
  2 Minuten, ohne Paperless 4 Sekunden. Darin steckt das Warten, bis Paperless wieder bereit ist
  (hier rund 30 Sekunden). **Das sagt nichts über große Datenmengen aus.** Dort dauert vor allem das
  Verschlüsseln länger.

**Nur nachgebildet:** Das NAS war ein anderes lokales Dateisystem im Arbeitsspeicher. Platzmangel
und ein fehlgeschlagenes Schreiben testen nur automatische Tests.

**Nicht getestet:** echtes NAS (CIFS, NFS) und ein NAS, das hängt, große Datenmengen, `sudo` und
root, systemd, ein anderes Gerät, Stromausfall, ARM, die Passwortabfrage von GnuPG, ein eigenes
Zertifikat und Archive anderer Paperless-Versionen.
