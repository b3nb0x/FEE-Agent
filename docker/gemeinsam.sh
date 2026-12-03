# Gemeinsamer Teil von sichern.sh und wiederherstellen.sh. Nicht direkt starten.
umask 077

abbruch() { echo "Abbruch: $1" >&2; exit 1; }

case "$(id -u)" in
    0|1000) ;;
    *) abbruch "Bitte mit sudo starten: Die Dienste laufen als Benutzer 1000." ;;
esac
case "$PWD" in *[,\"]*) abbruch "Der Pfad dieses Ordners darf kein Komma oder Anführungszeichen enthalten." ;; esac
command -v flock > /dev/null || abbruch "Der Befehl flock fehlt (Paket util-linux)."

# Arbeitsordner auf diesem Gerät. Die Sperre gilt auch für noch laufende Hilfscontainer
# eines hart beendeten Skripts.
basis=$PWD/.gesamtsicherung
[ ! -L "$basis" ] || abbruch "$basis ist eine Verknüpfung."
mkdir -p "$basis"
chmod 700 "$basis"
exec 9> "$basis/sperre"
flock -n 9 || abbruch "Es läuft schon eine Sicherung oder Wiederherstellung."
lauf=$basis/lauf
rm -rf "$lauf"  # Reste eines hart beendeten Laufs
mkdir "$lauf"

# Auch ausgeschaltetes Paperless und seine Volumes gehören dazu
compose() { docker compose --profile paperless "$@"; }

# Nie anzeigen. Liefert Projektname und echte Namen der Volumes.
konfig_lesen() {
    konfig=$(compose config) || abbruch "docker compose kann die Einstellungen nicht lesen."
    projekt=$(printf '%s\n' "$konfig" | sed -n 's/^name: //p')
    [ -n "$projekt" ] || abbruch "Der Projektname ist unbekannt."
}
abbild_suchen() {
    abbild=$(compose config --images fee-agent) && abbild=$(docker image inspect -f '{{.Id}}' "$abbild" 2> /dev/null) \
        || abbruch "Das Abbild von FEE-Agent fehlt. Bitte zuerst: docker compose build"
    hilfe=$projekt-gesamtsicherung-$$
}
volumes() {
    printf '%s\n' "$konfig" | awk '/^[^ ]/ {v = $1 == "volumes:"} v && /^  [^ ]/ {k = $1}
        v && /^    name:/ {print k $2}'
}
volume() { volumes | sed -n "s/^$1://p"; }
# Ordner eines Volumes, wenn es laut docker/installieren.sh in einem Ordner liegt, sonst leer
ordner() {
    printf '%s\n' "$konfig" | awk -v t="$1:" '/^[^ ]/ {v = $1 == "volumes:"} v && /^  [^ ]/ {k = $1}
        v && k == t && $1 == "device:" {print $2}'
}
volume_da() { docker volume inspect "$1" > /dev/null 2>&1; }

# Im Hintergrund starten und warten. Sonst reagiert die Shell erst nach dem Ende des
# Befehls auf Strg+C oder SIGTERM.
kind=
laufen() {
    { "$@" <&3 3<&- & } 3<&0
    kind=$!
    wait "$kind"
    set -- "$?"
    kind=
    return "$1"
}

# Hilfscontainer aus dem Abbild von FEE-Agent: ohne Netz und schreibgeschützt, /tmp nur im
# Arbeitsspeicher, ohne Docker-Protokoll (dort stünde sonst die Ausgabe). Rechte kommen nur
# dazu, wenn der Aufruf sie nennt.
hilfscontainer() {
    laufen docker run --rm --name "$hilfe" --pull never --network none --read-only \
        --log-driver none --cap-drop ALL --security-opt no-new-privileges:true \
        --tmpfs /tmp:mode=1777,noexec,nosuid,nodev,size=256m "$@"
}

# Für die Statusseite, FEE-Agent liest nur diese Zeitpunkte: stand_setzen zeit|fehler|offline ZEIT
stand_setzen() {
    st_d=geheimnisse/fee-agent
    [ -d "$st_d" ] && [ ! -L "$st_d" ] && [ ! -L "$st_d/gesamtsicherung.json" ] || return 0
    st_alt=$(cat "$st_d/gesamtsicherung.json" 2> /dev/null) || st_alt=
    st_neu=$(mktemp "$st_d/.gesamtsicherung.XXXXXX") || return 0
    {
        printf '{"format": 1'
        for st_k in zeit fehler offline; do
            st_w=$2
            [ "$st_k" = "$1" ] || st_w=$(printf '%s' "$st_alt" | sed -n "s/.*\"$st_k\": \([0-9]*\).*/\1/p")
            [ -z "$st_w" ] || printf ', "%s": %s' "$st_k" "$st_w"
        done
        echo '}'
    } > "$st_neu"
    [ "$(id -u)" -ne 0 ] || chown 1000:1000 "$st_neu"
    mv -f "$st_neu" "$st_d/gesamtsicherung.json"
}

hilfe_beenden() {
    [ -z "$kind" ] || kill "$kind" 2> /dev/null
    # Mit Zeitgrenze: Danach müssen die Dienste auf jeden Fall wieder starten
    [ -z "${hilfe:-}" ] || timeout 30 docker stop -t 10 "$hilfe" > /dev/null 2>&1
    [ -z "${hilfe:-}" ] || timeout 30 docker rm -f "$hilfe" > /dev/null 2>&1
    rm -rf "$lauf"
}
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 141' PIPE  # z. B. „… | head“: sonst endet die Shell ohne aufzuräumen
