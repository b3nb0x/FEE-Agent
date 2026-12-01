#!/bin/sh
# Daten einer alten Docker-Installation in die neue, noch leere kopieren.
# Der alte Ordner wird nur gelesen. Aufruf: docker/altdaten.sh /pfad/zum/alten/data
set -eu
ALT=$(cd "${1:?Aufruf: docker/altdaten.sh /pfad/zum/alten/data}" && pwd)
cd "$(dirname "$0")/.."
# Läuft FEE-Agent schon, ist seine feste Adresse belegt und der Befehl bricht ab
exec docker compose run --rm --no-deps -T --user 0 --cap-add CHOWN --cap-add DAC_OVERRIDE \
    --cap-add FOWNER -v "$ALT:/alt:ro" --entrypoint sh fee-agent -euc '
    [ -s /alt/config/feeagent.db ] || { echo "Abbruch: config/feeagent.db fehlt im alten Ordner."; exit 1; }
    [ -z "$(ls -A /data)" ] || { echo "Abbruch: Die neue Installation hat schon Daten."; exit 1; }
    cp -a /alt/. /data/
    chown -R 1000:1000 /data
    chmod 700 /data
    echo "Fertig. Der alte Ordner ist unverändert."'
