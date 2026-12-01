# Notfallplan (ausdrucken und ausfüllen)

**Nie Passwörter, private Schlüssel oder Kontrollcodes eintragen.** Nach jeder Änderung neu
ausdrucken. Einzelheiten: [SICHERUNG.md](SICHERUNG.md), Abschnitte 8, 11 und 12.

| Kontakt oder Ort | Name, Telefon oder Ort (von Hand ausfüllen) |
|---|---|
| Entscheidung im Notfall, Vertretung | |
| IT-Hilfe | |
| Datenschutz, rechtliche Beratung | |
| FEE-Agent-Gerät und Ordner | |
| NAS, Sicherungsordner, zuständige Person | |
| Schlüsselgerät | |
| Privater Schlüssel, Kopie 1 (verschlüsselt) | |
| Privater Schlüssel, Kopie 2 (anderer Ort) | |
| Umschlag mit Schlüsselpasswort (getrennt davon, **hier nur den Ort**) | |
| Widerrufszertifikat | |
| Fingerabdruck des Schlüssels | |
| Offline-Kopie der Sicherungen | |
| Eigene TLS-Zertifikate, falls benutzt | |
| Plan ausgedruckt am, geprüft von | |

## Immer zuerst

1. Ruhe bewahren, **nichts löschen**. Zeit, Anzeige und jeden Schritt aufschreiben.
2. Dringende Termine und Fristen sofort ohne FEE-Agent klären (Papierakte, beA, Gericht).
3. Nie `docker compose down -v`, `docker volume rm` oder `prune` ausführen.
4. **Meldepflichten und ihre Fristen sofort rechtlich prüfen lassen** (z. B. Datenschutz,
   Berufsrecht, Versicherung). Dieser Plan nennt absichtlich keine Fristen und ersetzt keine
   Rechtsberatung.

## Was ist passiert?

**Gerät defekt:** Gerät ausschalten und Festplatte nicht löschen. Ersatzgerät vorbereiten. Neueste
geprüfte Sicherung auf dem Schlüsselgerät entschlüsseln und prüfen, erst eine Probe und dann den
Ernstfall durchführen (Abschnitt 12). Neue CA auf alle Geräte, alte entfernen. **Nie zwei
Installationen gleichzeitig nutzen.**

**NAS weg oder gestohlen:** FEE-Agent läuft weiter, aber es entstehen keine neuen Sicherungen
auf dem NAS. Passwort des NAS-Kontos ändern. Offline-Kopien getrennt aufbewahren. Ein anderes NAS
einrichten, sofort sichern und die Sicherung prüfen. Die Sicherungen sind verschlüsselt, Diebstahl
trotzdem rechtlich prüfen lassen.

**Verdacht auf Angriff:** Gerät und NAS **vom Netz trennen**, aber möglichst nicht ausschalten (Spuren
im Arbeitsspeicher). Vom betroffenen Gerät nichts mehr sichern. IT-Hilfe und rechtliche Beratung
holen. Beweise sichern lassen. Auf einem **neu aufgesetzten** Gerät eine Sicherung von **vor** dem
Angriff nutzen, möglichst die Offline-Kopie. Danach alle Passwörter, den Paperless-Zugang, die
NAS-Zugänge und, wenn der private Schlüssel betroffen sein könnte, auch das Schlüsselpaar
ersetzen. **Alte CA auf allen Geräten entfernen.** Ein gültiges Archiv beweist nicht, woher es stammt.

**Schlüssel verloren:** Beide Kopien **und** das Passwort suchen. Fehlt beides dauerhaft, lassen sich
alte Sicherungen nicht mehr öffnen. **Das laufende System nicht löschen.** Sofort ein neues
Schlüsselpaar erstellen, bestätigen, sichern und eine Probe machen. **Schlüssel gestohlen:**
zusätzlich wie bei einem Angriff vorgehen. Ein Widerruf schützt alte Sicherungen nicht.

**Stromausfall:** Nach der Rückkehr des Stroms `docker compose ps` ausführen. Laufen Dienste nicht,
die vorher liefen (z. B. weil gerade gesichert wurde), `docker compose up -d --wait`. NAS
(`findmnt`) und Statusseite prüfen. Danach sichern. **Lief gerade eine Wiederherstellung: nichts
starten,** sondern Abschnitt 12 unter „Wenn die Wiederherstellung abbricht" lesen.

**Paperless gestört:** FEE-Agent funktioniert weiter, **die Originale liegen dort**. Statusseite,
`docker compose ps` und `docker compose logs paperless` ansehen (Logs nicht ungeprüft weitergeben).
Nichts in Paperless von Hand ändern und `paperless.json` nicht löschen. Vor jedem Eingriff, wenn
möglich, eine Gesamtsicherung machen. Nie ein älteres Abbild mit der vorhandenen Datenbank starten.

## Nach der Rettung

Konten, Fälle, Fristen und Dokumente stichprobenartig vergleichen, gelöschte Fälle prüfen,
Paperless erst abgleichen und dann fortsetzen, neue Gesamtsicherung machen und prüfen. Vorfall
und offene Punkte aufschreiben.

## Wiederherstellung regelmäßig üben

Auf einem **getrennten** Gerät, z. B. jedes Vierteljahr und nach jedem größeren Update: Sicherung
entschlüsseln, vollständig prüfen und als **Probe** wiederherstellen. Abwechselnd beide Kopien des
Schlüssels nutzen und danach alles Unverschlüsselte löschen. Wie oft geübt wird, legt die
Kanzlei fest. **Dieser Plan wurde noch nicht als echter Notfall geübt.**

| Datum | Sicherung vom | Schlüsselkopie | Dauer | Ergebnis, offene Punkte | Name |
|---|---|---|---|---|---|
| | | | | | |
| | | | | | |
| | | | | | |
| | | | | | |
