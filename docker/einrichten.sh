#!/bin/sh
# Einmal vor dem ersten Start: legt .env und zufällige Geheimnisse an.
# Vorhandene Dateien bleiben unverändert, kein Wert wird angezeigt.
set -eu
umask 077
cd "$(dirname "$0")/.."

case "$(id -u)" in
    0|1000) ;;
    *) echo "Bitte mit sudo starten: Die Dienste lesen die Geheimnisse als Benutzer 1000." >&2
       exit 1 ;;
esac

neu() {
    if [ -e "$1" ]; then
        [ -s "$1" ] || { echo "FEHLER: $1 ist leer. Bitte prüfen." >&2; exit 1; }
        echo "Bleibt unverändert: $1"
        return
    fi
    wert=$(head -c 32 /dev/urandom | od -An -v -tx1 | tr -d ' \n')
    [ "${#wert}" -eq 64 ] || { echo "FEHLER: Es ließ sich kein Zufallswert erzeugen." >&2; exit 1; }
    (set -C; printf %s "$wert" > "$1")  # -C: nie überschreiben
    echo "Neu angelegt: $1"
}

mkdir -p geheimnisse/paperless geheimnisse/fee-agent
chmod 700 geheimnisse geheimnisse/paperless geheimnisse/fee-agent
neu geheimnisse/paperless/schluessel
neu geheimnisse/paperless/admin-passwort
chmod 600 geheimnisse/paperless/schluessel geheimnisse/paperless/admin-passwort
# geheimnisse/ selbst bleibt bei root und schützt den Inhalt
[ "$(id -u)" -ne 0 ] || chown -R 1000:1000 geheimnisse/paperless geheimnisse/fee-agent

if [ -e .env ]; then
    echo "Bleibt unverändert: .env"
else
    cp .env.example .env
    echo "Neu angelegt: .env. Bitte jetzt die Pflichtangaben eintragen."
fi
