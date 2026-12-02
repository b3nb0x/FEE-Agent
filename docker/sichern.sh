#!/bin/sh
# Gesamtsicherung: FEE-Agent, Paperless, Valkey, geheimnisse/ und .env, verschlüsselt mit dem in
# FEE-Agent bestätigten öffentlichen Schlüssel. Nicht dabei: Caddy samt CA-Schlüssel.
# Die Dienste stehen dabei kurz still. Danach laufen genau die wieder, die vorher liefen.
# Aufruf: docker/sichern.sh /PFAD/ZUM/NAS    Anleitung: docs/SICHERUNG.md, Abschnitt 11
# Danach löscht es dort Gesamtsicherungen, die älter als FEE_GESAMT_TAGE (Vorgabe 90) sind.
# Die drei neuesten bleiben immer.
#
# Rückgabe: 0 = gesichert, 1 = nicht gesichert, 2 = ein Dienst läuft danach nicht richtig,
# 129/130/141/143 = abgebrochen
set -eu
[ $# -eq 1 ] || { echo "Aufruf: docker/sichern.sh /PFAD/ZUM/NAS" >&2; exit 1; }
ziel=$1
cd "$(dirname "$0")/.."
. docker/gemeinsam.sh

WARTEN_S=${FEE_SICHERN_WARTEN_S:-900}  # höchstens so lange auf Paperless warten
case "$WARTEN_S" in ''|*[!0-9]*) abbruch "FEE_SICHERN_WARTEN_S muss eine Zahl sein." ;; esac
TAGE=${FEE_GESAMT_TAGE:-90}  # so lange bleiben Gesamtsicherungen auf dem Ziel
case "$TAGE" in ''|*[!0-9]*|0*) abbruch "FEE_GESAMT_TAGE muss eine Zahl ab 1 sein." ;; esac

# ---------------------------------------------------------------- Anhalten und starten

angehalten=  # von diesem Skript, in der Reihenfolge zum Starten
gesund=      # vorher „healthy“

zustand() { docker inspect -f '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}' "$1"; }

# Container eines Dienstes, der läuft. Leer, wenn er nicht läuft.
laufend() {
    docker ps -q --no-trunc --filter "label=com.docker.compose.project=$projekt" \
        --filter "label=com.docker.compose.service=$1" \
        --filter label=com.docker.compose.oneoff=False
}

anhalten() {  # Container Sekunden
    angehalten="$1 $angehalten"  # zuerst merken: Der Befehl kann unterbrochen werden
    docker stop -t "$2" "$1" > /dev/null || abbruch "Ein Dienst ließ sich nicht anhalten."
}

dienste_starten() {
    startfehler=0
    alle=$angehalten
    for id in $alle; do
        # Auch ein unterbrochenes Anhalten läuft in Docker weiter. Erst abwarten, sonst
        # bliebe der Start wirkungslos.
        docker stop -t 90 "$id" > /dev/null 2>&1 || true
        if docker start "$id" > /dev/null; then
            # Gestartet: Ein Abbruch beim Warten hält ihn nicht noch einmal an
            angehalten=$(printf '%s\n' $angehalten | grep -vx "$id" | tr '\n' ' ') || :
        else
            startfehler=1
        fi
    done
    for id in $alle; do
        rest=180
        while :; do
            jetzt=$(zustand "$id") || jetzt=
            case "$jetzt $gesund " in
                "running healthy "*) break ;;
                "running "*" $id "*) ;;  # war gesund und muss es wieder werden
                "running "*) break ;;
                "restarting "*) ;;
                *) rest=0 ;;  # gar nicht gestartet: sofort melden
            esac
            rest=$((rest - 1))
            if [ "$rest" -le 0 ]; then
                startfehler=1
                break
            fi
            sleep 1
        done
    done
    angehalten=
    [ "$startfehler" -eq 0 ] || echo "FEHLER: Nach der Sicherung läuft ein Dienst nicht richtig.
Bitte sofort prüfen: docker compose ps
Starten: docker compose up -d --wait" >&2
    return "$startfehler"
}

beenden() {
    rc=$?
    trap '' HUP INT TERM PIPE
    set +e
    hilfe_beenden
    if [ -n "$angehalten" ]; then
        echo "Die Dienste werden wieder gestartet …" >&2
        dienste_starten || rc=2
    fi
    [ "$rc" -eq 0 ] || stand_setzen fehler "$(date +%s)"  # zeigt die Statusseite
    exit "$rc"
}
trap beenden EXIT

# ---------------------------------------------------------------- Vorher prüfen

konfig_lesen
# Sonst läge der alte Stand einer Probe als neueste Sicherung auf dem NAS
! printf '%s\n' "$konfig" | grep -q '^x-fee-probe: true$' || abbruch "Eine Probe wird nicht gesichert."
abbild_suchen
case "$ziel" in /*) ;; *) abbruch "Der Zielordner muss ein vollständiger Pfad sein." ;; esac
case "$ziel" in *[,\"]*) abbruch "Der Zielpfad darf kein Komma oder Anführungszeichen enthalten." ;; esac
echo "Ziel und Schlüssel werden geprüft …"
# Hängt das NAS hier, laufen alle Dienste noch
echt=$(timeout -s KILL 60 realpath -e -- "$ziel" 2> /dev/null) || abbruch "Der Zielordner fehlt oder antwortet nicht."
[ "$echt" = "$ziel" ] || abbruch "Der Zielpfad darf keine Verknüpfung enthalten und nicht mit / enden."
[ "$(timeout -s KILL 60 stat -c %d -- "$ziel")" != "$(stat -c %d /)" ] \
    || abbruch "Der Zielordner liegt auf der Systemfestplatte. Ist das NAS eingehängt?"
[ -f .env ] && [ -d geheimnisse ] && [ ! -L .env ] && [ ! -L geheimnisse ] \
    || abbruch ".env oder geheimnisse/ fehlt."

paperless_teile=0
set --
for teil in fee-daten paperless-daten paperless-dokumente valkey-daten; do
    name=$(volume "$teil")
    [ -n "$name" ] || abbruch "Das Volume $teil steht nicht in der Compose-Datei."
    if volume_da "$name"; then
        # Nur lesend und ohne Dateien aus dem Abbild hineinzukopieren
        set -- "$@" --mount "type=volume,src=$name,dst=/quelle/$teil,readonly,volume-nocopy"
        [ "$teil" = fee-daten ] || paperless_teile=$((paperless_teile + 1))
    elif [ "$teil" = fee-daten ]; then
        abbruch "Es gibt noch keine Daten von FEE-Agent."
    fi
done
case "$paperless_teile" in
    0|3) ;;
    *) abbruch "Von Paperless und Valkey fehlt ein Volume. Es wurde nichts geändert." ;;
esac
set -- "$@" --mount "type=bind,src=$PWD/geheimnisse,dst=/quelle/geheimnisse,readonly" \
    --mount "type=bind,src=$PWD/.env,dst=/quelle/env,readonly" \
    --mount "type=bind,src=$lauf,dst=/arbeit,readonly"

# root mit DAC_READ_SEARCH darf alles lesen (Benutzer 1000, 999 und root), aber nirgends schreiben
lesend() { hilfscontainer --user 0:0 --cap-add DAC_READ_SEARCH "$@"; }
modul="python -m feeagent.gesamtsicherung"

# Benutzer 1000 ohne Rechte: wie die Automatik von FEE-Agent
schreibend() {
    hilfscontainer --user 1000:1000 --mount "type=bind,src=$ziel,dst=/ziel" \
        --mount "type=bind,src=$lauf,dst=/arbeit,readonly" \
        --mount "type=volume,src=$(volume fee-daten),dst=/quelle/fee-daten,readonly,volume-nocopy" \
        "$abbild" $modul "$@"
}

fee=$(laufend fee-agent)
paperless=$(laufend paperless)
valkey=$(laufend valkey)
for id in $fee $paperless $valkey; do
    case "$(zustand "$id")" in
        paused*) abbruch "Ein Dienst ist pausiert. Es wurde nichts geändert." ;;
        "running healthy") gesund="$gesund $id" ;;
    esac
done

if [ -n "$fee" ]; then  # im Betrieb nur dort: Er kennt seine WAL-Datei
    laufen docker exec "$fee" $modul schluessel /data/config/feeagent.db > "$lauf/schluessel.json"
else
    lesend "$@" "$abbild" $modul schluessel /quelle/fee-daten/config/feeagent.db > "$lauf/schluessel.json"
fi || abbruch "Es wurde nichts geändert."
# Nie in $(…): Dort würde ein Abbruch erst nach dem Ende des Befehls bemerkt
lesend "$@" "$abbild" $modul groesse > "$lauf/groesse" || abbruch "Es wurde nichts geändert."
read -r bytes < "$lauf/groesse"
# Der Ordner enthält nur den öffentlichen Schlüssel und später die verschlüsselte Datei
[ "$(id -u)" -ne 0 ] || chown -R 1000:1000 "$lauf"
schreibend ziel "$bytes" || abbruch "Es wurde nichts geändert."

version=$(git -c safe.directory="$PWD" rev-parse HEAD 2> /dev/null) || version=unbekannt
[ -z "$(git --no-optional-locks -c safe.directory="$PWD" status --porcelain -uno 2> /dev/null)" ] || version="$version-geaendert"
abbilder=$(docker ps -aq --filter "label=com.docker.compose.project=$projekt" | xargs -r docker inspect \
    -f '{{index .Config.Labels "com.docker.compose.service"}}={{.Config.Image}}@{{.Image}}' | sort -u)

# ---------------------------------------------------------------- Stillstand

beginn=$(date +%s)
for id in $fee; do
    echo "FEE-Agent wird angehalten …"
    anhalten "$id" 30
done

if [ -n "$paperless" ]; then
    echo "Warten, bis Paperless fertig ist (höchstens $WARTEN_S Sekunden) …"
    laufen timeout -k 10 "$((WARTEN_S + 60))" docker exec -i -w /usr/src/paperless/src "$paperless" \
        /command/with-contenv python3 - "$WARTEN_S" < docker/paperless/ruhe.py \
        || abbruch "Es ist nicht sicher, dass Paperless fertig ist. Bitte später erneut versuchen.
Bleibt der Fehler: docker compose ps und docs/SICHERUNG.md, Abschnitt 11"
fi
[ -z "$paperless$valkey" ] || echo "Paperless und Valkey werden angehalten …"
for id in $paperless $valkey; do
    anhalten "$id" 90
    [ "$(docker inspect -f '{{.State.ExitCode}}' "$id")" != 137 ] \
        || abbruch "Paperless oder Valkey ließ sich nicht sauber beenden."
done
volumes | while IFS=: read -r teil name; do
    case "$teil" in caddy-daten) continue ;; esac
    [ -z "$(docker ps -q --filter "volume=$name")" ] || exit 1
done || abbruch "Ein anderer Container benutzt die Daten noch (docker ps)."

if [ "$paperless_teile" -eq 3 ]; then
    # Letzte Prüfung am stehenden Bestand, auch wenn Paperless vorher schon aus war. Liest
    # die Datei so ein, wie Valkey sie beim nächsten Start lesen würde.
    valkey_abbild=$(printf '%s\n' "$konfig" | awk '/^[^ ]/ {s = $1 == "services:"}
        s && /^  [^ ]/ {d = $1} s && d == "valkey:" && /^    image:/ {print $2}')
    hilfscontainer --user 999:1000 --entrypoint sh \
        --mount "type=volume,src=$(volume valkey-daten),dst=/data,readonly,volume-nocopy" "$valkey_abbild" -euc '
        valkey-server --port 0 --unixsocket /tmp/s --save "" --dir /data > /dev/null 2>&1 &
        n=0
        until [ "$(valkey-cli -s /tmp/s ping 2> /dev/null)" = PONG ]; do
            n=$((n + 1)); [ "$n" -lt 60 ]; kill -0 $!; sleep 1
        done
        valkey-cli -s /tmp/s eval "for _, k in ipairs(redis.call(\"KEYS\", \"celery*\")) do
            if redis.call(\"TYPE\", k).ok == \"list\" then return 1 end end
            return redis.call(\"EXISTS\", \"unacked\")" 0' > "$lauf/wartend" || :
    [ "$(cat "$lauf/wartend")" = 0 ] || abbruch "In Valkey warten noch Aufgaben, oder der Bestand ist nicht lesbar.
Paperless starten, abwarten und dann erneut sichern. Nach einem Absturz kann das etwa eine Stunde dauern."
fi

echo "Die Daten werden geprüft und verschlüsselt …"
zeit=$(date +%s)
lesend "$@" "$abbild" $modul sichern "$version" "$abbilder" > "$lauf/archiv.gpg" 2> "$lauf/meldung" || {
    cat "$lauf/meldung" >&2
    abbruch "Es wurde nichts gesichert."
}
fertig=0
if [ -n "$angehalten" ]; then
    dienste_starten || fertig=2
    echo "Stillstand: $(($(date +%s) - beginn)) Sekunden"
fi

# ---------------------------------------------------------------- Aufs Ziel kopieren

[ "$(id -u)" -ne 0 ] || chown 1000:1000 "$lauf/archiv.gpg"
name=fee-gesamt-$(date -d "@$zeit" +%Y%m%d-%H%M%S)-$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n').tar.gpg
echo "Prüfen und aufs Ziel kopieren. Die Dienste laufen dabei …"
# Prüfsumme und Größe hat der Hilfscontainer gemeldet. So fällt eine abgeschnittene Datei auf.
read -r summe laenge < "$lauf/meldung"
schreibend ablegen "$name" "$summe" "$laenge" || { echo "FEHLER: Es wurde nichts gesichert." >&2; exit $((fertig ? 2 : 1)); }

stand_setzen zeit "$zeit"
echo "Gesichert: $ziel/$name"
if schreibend aufraeumen "$TAGE" > "$lauf/geloescht"; then
    echo "Gelöscht, weil älter als $TAGE Tage: $(cat "$lauf/geloescht") Gesamtsicherung(en)"
else
    echo "WARNUNG: Gesichert, aber alte Gesamtsicherungen wurden nicht gelöscht." >&2
    stand_setzen fehler "$(date +%s)"  # Rückgabe bleibt: gesichert ist trotzdem
fi
exit "$fertig"
