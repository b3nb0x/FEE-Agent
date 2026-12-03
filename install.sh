#!/bin/sh
# Lädt FEE-Agent in den Ordner fee-agent (anderer Ordner: FEE_ZIEL=/pfad) und startet die
# geführte Einrichtung docker/installieren.sh. Braucht Docker mit Compose, kein git.
#   curl -fsSL https://raw.githubusercontent.com/b3nb0x/FEE-Agent/main/install.sh | sh
#   wget -qO- https://raw.githubusercontent.com/b3nb0x/FEE-Agent/main/install.sh | sh
# Noch einmal gestartet, holt es den neuesten Stand. .env, geheimnisse/ und Daten bleiben.
set -eu

los() {
    abbruch() { echo "Abbruch: $1" >&2; exit 1; }
    docker compose version > /dev/null 2>&1 || abbruch "Docker mit Compose fehlt oder ist für diesen Benutzer gesperrt (dann mit sudo: … | sudo sh)."
    # Die Fragen brauchen die Tastatur, die Eingabe ist hier aber dieses Skript selbst
    [ -t 0 ] || (: < /dev/tty) 2> /dev/null || abbruch "Kein Terminal. Bitte in einer Anmeldung per SSH starten."
    ziel=${FEE_ZIEL:-fee-agent}
    url=https://github.com/b3nb0x/FEE-Agent/archive/refs/heads/main.tar.gz
    mkdir -p "$ziel"
    cd "$ziel"
    echo "FEE-Agent wird nach $PWD geladen …"
    if command -v curl > /dev/null; then curl -fsSL "$url"; else wget -qO- "$url"; fi > .fee-agent.tar.gz \
        || abbruch "Der Download ging nicht."
    tar -xzf .fee-agent.tar.gz --strip-components=1 || abbruch "Das Archiv ist beschädigt."
    rm -f .fee-agent.tar.gz
    [ -t 0 ] || exec < /dev/tty
    exec sh docker/installieren.sh
}
los  # erst hier: Ein abgebrochener Download dieses Skripts führt nichts halb aus
