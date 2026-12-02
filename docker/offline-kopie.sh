#!/bin/sh
# Neueste Gesamtsicherung vom NAS auf einen sonst nicht angeschlossenen Datenträger kopieren.
# Die Kopie wird neu gelesen und verglichen. Vorhandene Dateien werden nie ersetzt oder gelöscht.
# Aufruf: docker/offline-kopie.sh /PFAD/ZUM/NAS /PFAD/ZUM/DATENTRÄGER
# Anleitung: docs/SICHERUNG.md, Abschnitt 6
set -eu
[ $# -eq 2 ] || { echo "Aufruf: docker/offline-kopie.sh /PFAD/ZUM/NAS /PFAD/ZUM/DATENTRÄGER" >&2; exit 1; }
nas=$1
usb=$2
cd "$(dirname "$0")/.."
. docker/gemeinsam.sh
teil=
trap 'rm -rf "$lauf"; [ -z "$teil" ] || rm -f "$teil"' EXIT

for o in "$nas" "$usb"; do
    case "$o" in /*) ;; *) abbruch "Beide Ordner müssen vollständige Pfade sein." ;; esac
    echt=$(timeout -s KILL 60 realpath -e -- "$o" 2> /dev/null) || abbruch "$o fehlt oder antwortet nicht."
    [ "$echt" = "$o" ] && [ -d "$o" ] || abbruch "$o ist kein Ordner ohne Verknüpfung (und darf nicht mit / enden)."
done
geraet() { timeout -s KILL 60 stat -c %d -- "$1"; }
[ "$(geraet "$usb")" != "$(geraet /)" ] || abbruch "Der Datenträger liegt auf der Systemfestplatte. Ist er eingehängt?"
[ "$(geraet "$usb")" != "$(geraet "$nas")" ] || abbruch "Die Offline-Kopie muss auf einem anderen Datenträger als das NAS liegen."

name=$(timeout -s KILL 60 ls -- "$nas" | grep -E '^fee-gesamt-[0-9]{8}-[0-9]{6}-[0-9a-f]{8}\.tar\.gpg$' | sort | tail -n 1) \
    && [ -n "$name" ] || abbruch "Auf dem NAS liegt keine Gesamtsicherung."
[ -f "$nas/$name" ] && [ ! -L "$nas/$name" ] || abbruch "$name ist keine normale Datei."

if [ -e "$usb/$name" ] || [ -L "$usb/$name" ]; then
    echo "$name liegt schon auf dem Datenträger und wird nur verglichen …"
else
    echo "$name wird kopiert …"
    teil=$usb/.$name.part
    cp -- "$nas/$name" "$teil"
    sync -f "$teil"
    mv -n -- "$teil" "$usb/$name"
    [ ! -e "$teil" ] || abbruch "Auf dem Datenträger liegt inzwischen eine andere Datei $name."
    teil=
fi
[ -f "$usb/$name" ] && [ ! -L "$usb/$name" ] || abbruch "$usb/$name ist keine normale Datei."
cmp -s -- "$nas/$name" "$usb/$name" || abbruch "Die Kopie stimmt nicht mit dem NAS überein. Bitte $usb/$name löschen und erneut versuchen."
stand_setzen offline "$(date +%s)"
echo "Offline-Kopie geprüft: $usb/$name
Den Datenträger jetzt auswerfen, abziehen und getrennt aufbewahren."
