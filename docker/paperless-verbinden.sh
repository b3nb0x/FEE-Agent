#!/bin/sh
# FEE-Agent mit dem laufenden Paperless verbinden. Darf mehrmals laufen.
# Der Token kommt nur in geheimnisse/fee-agent/paperless.json und wird nie angezeigt.
# Das Admin-Passwort von Paperless wird nicht gebraucht.
set -eu
umask 077
cd "$(dirname "$0")/.."
ordner=geheimnisse/fee-agent
ziel=$ordner/paperless.json

abbruch() { echo "Abbruch: $1" >&2; exit 1; }

case "$(id -u)" in
    0|1000) ;;
    *) abbruch "Bitte mit sudo starten: FEE-Agent liest den Zugang als Benutzer 1000." ;;
esac
[ -d "$ordner" ] && [ ! -L "$ordner" ] || abbruch "Bitte zuerst docker/einrichten.sh ausführen."
[ ! -L "$ziel" ] && { [ ! -e "$ziel" ] || [ -f "$ziel" ]; } || abbruch "$ziel ist keine normale Datei."

neu=$(mktemp "$ordner/.paperless.XXXXXX")
trap 'rm -f "$neu"' EXIT
trap 'exit 1' HUP INT TERM

# with-contenv: erst damit kennt Django die Einstellungen aus den Geheimnissen
docker compose exec -T -w /usr/src/paperless/src paperless \
    /command/with-contenv python3 - < docker/paperless/zugang.py > "$neu" \
    || abbruch "Paperless ließ sich nicht einrichten (siehe oben). Läuft es? Prüfen: docker compose ps"
kennung() { sed -n 's/^{"kennung": "\([0-9a-f]\{16\}\)", .*"token": "[0-9a-f]\{40\}"}$/\1/p' "$1"; }
wert=$(kennung "$neu")
[ -n "$wert" ] && [ "$(wc -l < "$neu")" -eq 1 ] || abbruch "Paperless hat unerwartet geantwortet."

# Vor dem Einsetzen und auch, wenn sie schon stimmt: FEE-Agent liest als Benutzer 1000
[ "$(id -u)" -ne 0 ] || chown 1000:1000 "$neu"
if [ -e "$ziel" ]; then
    [ "$(kennung "$ziel")" = "$wert" ] || abbruch "$ziel gehört zu einem anderen Paperless oder ist \
beschädigt und bleibt unverändert. Vor dem Ersetzen docs/INSTALLATION.md lesen."
    if cmp -s "$neu" "$ziel"; then
        [ "$(id -u)" -ne 0 ] || chown 1000:1000 "$ziel"
        chmod 600 "$ziel"
        echo "Schon verbunden. Der Zugang gilt und bleibt unverändert."
        exit 0
    fi
    echo "Der bisherige Token gilt nicht mehr und wird ersetzt."
fi
mv -f "$neu" "$ziel"
echo "Verbunden. Jetzt in FEE-Agent unter „Verwaltung“ → „Paperless“ die Verbindung testen."
