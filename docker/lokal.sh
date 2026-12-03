#!/bin/sh
# Schreibt docker-compose.lokal.yml aus den Angaben in .env neu: Ordner statt Docker-Volumes
# (FEE_ORDNER), beA-Posteingang (FEE_BEA_ORDNER), Ziel für automatische Sicherungen
# (FEE_SICHERUNG_ORDNER). docker/installieren.sh ruft es auf und trägt die Datei in
# COMPOSE_FILE ein. FEE_ORDNER nie ändern, solange es die Volumes schon gibt.
set -eu
umask 077
cd "$(dirname "$0")/.."

# Leer oder ein vollständiger Pfad ohne Sonderzeichen: Er steht ungeschützt in der YAML-Datei
pfad() {
    w=$(sed -n "s/^$1=//p" .env | tail -n 1)
    w=${w%/}
    case "$w" in
        "") ;;
        [!/]*|*[!A-Za-z0-9._/-]*)
            echo "Abbruch: $1 in .env muss ein vollständiger Pfad sein, nur aus Buchstaben ohne Umlaute, Ziffern und . _ - /" >&2
            exit 1 ;;
    esac
    printf %s "$w"
}
ordner=$(pfad FEE_ORDNER)
bea=$(pfad FEE_BEA_ORDNER)
sicherung=$(pfad FEE_SICHERUNG_ORDNER)

einhaengen() { echo "      - {type: bind, source: $1, target: $2, bind: {create_host_path: false}}"; }
{
    echo "# Erzeugt von docker/lokal.sh aus .env. Nicht von Hand ändern."
    if [ -n "$bea$sicherung" ]; then
        echo "services:"
        echo "  fee-agent:"
        [ -z "$sicherung" ] || echo "    environment: {FEE_BACKUP_EXTERN: /sicherung}"
        echo "    volumes:"
        [ -z "$bea" ] || einhaengen "$bea" /bea-inbox
        [ -z "$sicherung" ] || einhaengen "$sicherung" /sicherung
    else
        echo "services: {}"
    fi
    if [ -n "$ordner" ]; then
        # Weiter Docker-Volumes mit gleichem Namen, nur liegen sie im Ordner: So bleiben
        # sichern.sh und wiederherstellen.sh gleich. Caddy, Valkey und KI-Modell bleiben bei Docker.
        echo "volumes:"
        for teil in fee-daten paperless-daten paperless-dokumente; do
            echo "  $teil: {driver_opts: {type: none, o: bind, device: $ordner/$teil}}"
        done
    fi
} > docker-compose.lokal.yml.neu
mv -f docker-compose.lokal.yml.neu docker-compose.lokal.yml
