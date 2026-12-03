#!/bin/sh
# Entschlüsselte Gesamtsicherung in eine neue, leere Installation zurückspielen.
# Vorhandene Daten werden nie überschrieben oder gelöscht. Vorgabe ist eine abgeschottete Probe.
# Aufruf: docker/wiederherstellen.sh [--ernstfall] /PFAD/fee-gesamt-….tar
# Anleitung: docs/SICHERUNG.md, Abschnitt 12
set -eu
modus=probe
if [ "${1:-}" = --ernstfall ]; then
    modus=ernstfall
    shift
fi
[ $# -eq 1 ] && [ -f "$1" ] || {
    echo "Aufruf: docker/wiederherstellen.sh [--ernstfall] /PFAD/fee-gesamt-….tar (entschlüsselt)" >&2
    exit 1
}
archiv=$(realpath -e -- "$1")
cd "$(dirname "$0")/.."
. docker/gemeinsam.sh

neue_volumes=  # von diesem Skript angelegt
neue_dateien=
beenden() {
    rc=$?
    trap '' HUP INT TERM PIPE
    set +e
    hilfe_beenden
    if [ "$rc" -ne 0 ] && [ -n "$neue_volumes" ]; then
        echo "
Nicht fertig. Die neuen Volumes sind gesperrt. Bitte NICHTS starten und nicht einrichten.sh
ausführen. Für einen neuen Versuch zuerst nur das entfernen, was dieser Lauf angelegt hat:
  docker volume rm$neue_volumes" >&2
        [ -z "$neue_dateien" ] || echo "  rm -r$neue_dateien" >&2
    fi
    exit "$rc"
}
trap beenden EXIT

# ---------------------------------------------------------------- Ist alles leer?

[ ! -L geheimnisse ] && { [ ! -e geheimnisse ] || [ -z "$(ls -A geheimnisse)" ]; } \
    || abbruch "geheimnisse/ hat schon Inhalt. Es wurde nichts geändert."
[ ! -e .env.aus-sicherung ] || abbruch ".env.aus-sicherung gibt es schon. Es wurde nichts geändert."
# Werte aus der Shell gehen bei jedem docker compose vor .env und könnten die Probe später
# ungeschützt starten. Erlaubt sind nur die vier für die neue .env, und nur passend zu ihr.
for v in $(env | sed -n 's/^\(COMPOSE_[A-Z_]*\|FEE_[A-Z_]*\)=.*/\1/p'); do
    case "$v" in
        COMPOSE_PROJECT_NAME|FEE_DOCKER_PRAEFIX|FEE_HTTPS_PORT|FEE_HTTP_PORT)
            [ ! -e .env ] || grep -qxF "$v=$(printenv "$v")" .env || abbruch "$v ist in der Shell anders gesetzt als in .env." ;;
        *) abbruch "$v ist in der Shell gesetzt. Bitte entfernen (unset $v), Werte gehören in .env." ;;
    esac
done
neue_env=
if [ ! -e .env ] && [ ! -L .env ]; then
    [ "$modus" = probe ] || abbruch ".env fehlt. Für den Ernstfall .env.example nach .env kopieren und
die Werte für DIESES Gerät eintragen. Die alten Werte gelten nie von selbst."
    neue_env=$lauf/env
    cat > "$neue_env" << ENDE
# Nur für die Probe, angelegt von docker/wiederherstellen.sh
COMPOSE_PROJECT_NAME=${COMPOSE_PROJECT_NAME:-fee-probe}
COMPOSE_FILE=docker-compose.yml:docker-compose.probe.yml
FEE_DOCKER_PRAEFIX=${FEE_DOCKER_PRAEFIX:-10.231.78}
FEE_ADRESSE=localhost
FEE_TRUSTED_NETS=127.0.0.1
FEE_HTTPS_PORT=${FEE_HTTPS_PORT:-18443}
FEE_HTTP_PORT=${FEE_HTTP_PORT:-18080}
COMPOSE_PROFILES=paperless
ENDE
    export COMPOSE_ENV_FILES="$neue_env"
fi
konfig_lesen

# Geprüft wird, was Compose wirklich benutzt, auch mit Werten aus der Umgebung
hat() { printf '%s\n' "$konfig" | grep -qE "$1"; }
if [ "$modus" = probe ]; then
    hat '^x-fee-probe: true$' \
        || abbruch "Das ist keine Probe-Umgebung: In .env fehlt docker-compose.probe.yml. Es wurde nichts geändert."
    [ "$projekt" != fee-kanzlei ] || abbruch "Eine Probe braucht einen eigenen COMPOSE_PROJECT_NAME."
    ! hat '(subnet|ipv4_address): 10\.231\.77\.' || abbruch "Eine Probe braucht einen eigenen FEE_DOCKER_PRAEFIX."
    ! printf '%s\n' "$konfig" | grep 'host_ip:' | grep -qv 'host_ip: 127\.0\.0\.1$' \
        || abbruch "Eine Probe darf nur über 127.0.0.1 erreichbar sein."
    ! hat 'FEE_BACKUP_EXTERN: [^"]' || abbruch "Eine Probe darf kein Sicherungsziel haben."
    ! hat '^  ki:$' || abbruch "Eine Probe darf keine Verbindung nach außen haben (docker-compose.ki.yml)."
elif hat '^x-fee-probe: true$'; then
    abbruch "Die .env gehört zu einer Probe. Es wurde nichts geändert."
fi
[ -z "$(docker ps -aq --filter "label=com.docker.compose.project=$projekt")" ] \
    || abbruch "Das Projekt $projekt hat schon Container. Es wurde nichts geändert."
for name in $(volumes | cut -d: -f2); do
    ! volume_da "$name" || abbruch "Das Volume $name gibt es schon. Es wurde nichts geändert."
done
# Liegen die Daten in Ordnern, müssen auch sie leer sein. Sie gehören root wie ein neues
# Volume: Sonst darf der Hilfscontainer dort nichts anlegen.
for teil in fee-daten paperless-daten paperless-dokumente; do
    o=$(ordner "$teil")
    [ -z "$o" ] || { [ -d "$o" ] && [ ! -L "$o" ] && [ -z "$(ls -A "$o")" ] && [ "$(stat -c %u "$o")" = 0 ]; } \
        || abbruch "Der Ordner $o muss vorhanden und leer sein und root gehören. Es wurde nichts geändert."
done
# Das KI-Modell gehört nicht zur Sicherung und darf schon da sein
[ -z "$(docker volume ls -q --filter "label=com.docker.compose.project=$projekt" | grep -vxF "${projekt}_ki-modelle")" ] \
    || abbruch "Das Projekt $projekt hat schon Volumes. Es wurde nichts geändert."

if [ -n "$neue_env" ]; then  # Das braucht auch „docker compose build“
    [ "$(id -u)" -ne 0 ] || chown root:root "$neue_env"
    mv -nT "$neue_env" .env
    unset COMPOSE_ENV_FILES
    echo "Neu angelegt: .env für die Probe"
fi
abbild_suchen

# ---------------------------------------------------------------- Prüfen, noch ohne Volumes

mkdir "$lauf/einrichtung"
[ "$(id -u)" -ne 0 ] || chown 1000:1000 "$lauf" "$lauf/einrichtung"
modul="python -m feeagent.gesamtsicherung"
echo "Das ganze Archiv wird geprüft …"
hilfscontainer -i --user 1000:1000 --mount "type=bind,src=$lauf,dst=/arbeit" \
    "$abbild" $modul pruefen - "$modus" < "$archiv" > "$lauf/ergebnis" \
    || abbruch "Das Archiv wurde abgelehnt. Es wurden keine Daten angelegt."
read -r summe bytes paperless < "$lauf/ergebnis"

# ---------------------------------------------------------------- In neue Volumes entpacken

teile=fee-daten
[ "$paperless" = ohne ] || teile="$teile paperless-daten paperless-dokumente"
[ "$paperless" = ohne ] || [ "$modus" = probe ] || teile="$teile valkey-daten"
set --
for teil in $teile; do
    name=$(volume "$teil")
    # Die Kennzeichen setzt sonst Compose. Ohne sie warnt es bei jedem Start.
    o=$(ordner "$teil")
    # shellcheck disable=SC2086  # o ist ein geprüfter Pfad ohne Leerzeichen (docker/lokal.sh)
    docker volume create ${o:+--opt type=none --opt o=bind --opt device=$o} \
        --label "com.docker.compose.project=$projekt" \
        --label "com.docker.compose.volume=$teil" "$name" > /dev/null
    neue_volumes="$neue_volumes $name"
    set -- "$@" --mount "type=volume,src=$name,dst=/ziel/$teil,volume-nocopy"
done
# root darf in den neuen Volumes schreiben. CHOWN braucht er für die ursprünglichen
# Eigentümer, sonst nichts. Das Archiv selbst kommt nur über die Eingabe.
entpacken() { hilfscontainer --user 0:0 --cap-add CHOWN "$@"; }
echo "Die Daten werden entpackt und noch einmal geprüft …"
entpacken -i "$@" "$abbild" $modul uebernehmen "$modus" "$summe" "$bytes" < "$archiv" \
    || abbruch "Die Wiederherstellung ist fehlgeschlagen."

[ ! -d geheimnisse ] || rmdir geheimnisse
neue_dateien=" geheimnisse .env.aus-sicherung"
mv -T "$lauf/einrichtung/env" .env.aus-sicherung
if [ "$(id -u)" -eq 0 ]; then
    chown root:root .env.aus-sicherung "$lauf/einrichtung/geheimnisse"
fi
mv -T "$lauf/einrichtung/geheimnisse" geheimnisse
entpacken "$@" "$abbild" $modul freigeben || abbruch "Die Wiederherstellung ist nicht vollständig."

# ---------------------------------------------------------------- Fertig

echo "
Wiederhergestellt ($modus), Projekt $projekt. Es wurde noch nichts gestartet.
FEE-Agent ist angehalten: kein Senden, kein Löschen und keine automatische Sicherung.
Die alten Einstellungen stehen nur zum Nachlesen in .env.aus-sicherung. Sie gelten nicht."
aktiv=ohne
! docker compose config --services | grep -qx paperless || aktiv=mit
[ "$aktiv" = "$paperless" ] || echo "Achtung: Die Sicherung ist $paperless Paperless, .env aber $aktiv. Vor dem Start bei
COMPOSE_PROFILES=paperless in .env anpassen (docs/INSTALLATION.md)."
if [ "$modus" = probe ]; then
    echo "Weiter mit: docker compose up -d --wait   (docs/SICHERUNG.md, Abschnitt 12)
Nie paperless-verbinden.sh ausführen und docker-compose.probe.yml nicht aus .env entfernen."
else
    echo "Vor dem Start docs/SICHERUNG.md, Abschnitt 12 lesen: erst Abgleich, dann „Fortsetzen“."
fi
