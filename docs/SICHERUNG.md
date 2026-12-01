# Automatische verschlüsselte Sicherung auf ein NAS

FEE-Agent sichert einmal am Tag Datenbank und Fälle (samt Archiv), verschlüsselt sie und legt
sie auf einem NAS ab. Auf diesem Rechner liegt **nur der öffentliche Schlüssel**. Entschlüsseln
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

**Docker:** In `docker-compose.yml` die vorbereiteten Zeilen (Bind-Mount und `FEE_BACKUP_EXTERN`)
einkommentieren und `source` anpassen. `create_host_path: false` verhindert, dass Docker einen
fehlenden Ordner anlegt. Hänge das NAS **vor** dem Container ein und erstelle den Container
nach jedem neuen Einhängen mit `docker compose up -d --force-recreate fee-agent` neu. Sonst
sieht er das NAS vielleicht nicht. Im Container läuft FEE-Agent als Benutzer 1000: Er muss auf
dem Ziel schreiben dürfen (beim Einhängen einstellen, nicht mit `chmod 777`). **Paperless, die
Zertifikate von Caddy, `.env` und `geheimnisse/` sind noch nicht in der Sicherung.**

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
