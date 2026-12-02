#!/bin/sh
# Lädt das Modell für die lokale KI (Profil ki-lokal) in das Volume ki-modelle.
# Feste Adresse und Prüfsumme: Eine veränderte Datei wird nicht genommen. Eine vorhandene Datei
# wird nur geprüft, nie ersetzt. Anleitung: docs/INSTALLATION.md, „Lokale KI im selben Gerät“
#
# Ein anderes Modell (eigene Verantwortung: Lizenz, Qualität, Herkunft) gehört nicht hierher,
# sondern von Hand ins Volume. Siehe dieselbe Anleitung.
set -eu
cd "$(dirname "$0")/.."

DATEI=Ministral-3-3B-Instruct-2512-Q4_K_M.gguf
QUELLE=https://huggingface.co/mistralai/Ministral-3-3B-Instruct-2512-GGUF
REVISION=eb599d408350ea2bb60452cb86be7c7b2fc28227
SHA256=9ed150d4367e68df0ac8e1540f6ddc65b42d0ee26378329d1ecbca60f93fc5f8
BYTES=2147023008
LIZENZ="Apache-2.0 (kommerzielle Nutzung erlaubt), Mistral AI, $QUELLE"

abbruch() { echo "Abbruch: $1" >&2; exit 1; }

compose() { docker compose --profile ki-lokal "$@"; }
konfig=$(compose config) || abbruch "docker compose kann die Einstellungen nicht lesen."
modell=$(printf '%s\n' "$konfig" | awk '$0 == "      - --model" {getline; sub(/.*\/modelle\//, ""); print}')
[ "$modell" = "$DATEI" ] || abbruch "In .env steht FEE_KI_MODELL=$modell. Dieses Skript lädt nur $DATEI.
Ein anderes Modell bitte von Hand ins Volume legen (docs/INSTALLATION.md)."
projekt=$(printf '%s\n' "$konfig" | sed -n 's/^name: //p')
volume=$(printf '%s\n' "$konfig" | awk '/^[^ ]/ {v = $1 == "volumes:"} v && /^  [^ ]/ {k = $1}
    v && /^    name:/ && k == "ki-modelle:" {print $2}')
abbild=$(compose config --images ki)
[ -n "$projekt" ] && [ -n "$volume" ] && [ -n "$abbild" ] || abbruch "Dienst ki oder Volume ki-modelle fehlt."

echo "Modell:  $DATEI ($((BYTES / 1000000)) MB)"
echo "Lizenz:  $LIZENZ"
echo "Ziel:    Docker-Volume $volume"

# Die Kennzeichen setzt sonst Compose. Ohne sie warnt es bei jedem Start.
docker volume inspect "$volume" > /dev/null 2>&1 || docker volume create \
    --label "com.docker.compose.project=$projekt" --label com.docker.compose.volume=ki-modelle \
    "$volume" > /dev/null

# Hilfscontainer aus dem Abbild der KI (hat curl): nur dieses Volume, sonst schreibgeschützt.
# Die Datei heißt erst nach bestandener Prüfung wie das Modell.
docker run --rm --pull missing --read-only --cap-drop ALL --security-opt no-new-privileges:true \
    --log-driver none --tmpfs /tmp:size=1m --mount "type=volume,src=$volume,dst=/modelle" \
    -e DATEI="$DATEI" -e URL="$QUELLE/resolve/$REVISION/$DATEI" -e SHA256="$SHA256" \
    --entrypoint sh "$abbild" -euc '
    cd /modelle
    pruefen() { echo "$SHA256  $1" | sha256sum -c --status; }
    if [ -e "$DATEI" ]; then
        pruefen "$DATEI" || { echo "Abbruch: $DATEI liegt schon im Volume, hat aber eine andere Prüfsumme.
Sie wurde nicht ersetzt. Bitte prüfen und von Hand entfernen." >&2; exit 1; }
        echo "Schon vorhanden und geprüft."
        exit 0
    fi
    rm -f ".teil-$DATEI"
    echo "Wird geladen …"
    curl -fL --proto =https --retry 3 --progress-bar -o ".teil-$DATEI" "$URL"
    pruefen ".teil-$DATEI" || { rm -f ".teil-$DATEI"; echo "Abbruch: Prüfsumme falsch. Nichts gespeichert." >&2; exit 1; }
    chmod 444 ".teil-$DATEI"
    chmod 755 .
    mv -n ".teil-$DATEI" "$DATEI"
    echo "Geladen und geprüft."'
echo "Starten: COMPOSE_PROFILES=ki-lokal in .env eintragen (mit Paperless: paperless,ki-lokal), dann
  docker compose up -d --wait"
