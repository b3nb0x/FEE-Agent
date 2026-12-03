#!/bin/sh
# Geführte Einrichtung: fragt Adresse, Zusatzdienste, Speicherort und Herkunft der Abbilder ab,
# trägt alles in .env ein und schreibt docker-compose.lokal.yml (docker/lokal.sh).
# Darf mehrmals laufen: Die bisherigen Angaben sind die Vorgaben. Auf Wunsch startet es danach
# alles, verbindet Paperless, legt den ersten Admin an und holt das Zertifikat der CA.
set -eu
umask 077
cd "$(dirname "$0")/.."
sh docker/einrichten.sh

abbruch() { echo "Abbruch: $1" >&2; exit 1; }
wert() { sed -n "s/^$1=//p" .env | tail -n 1; }
setze() {  # Zeile ersetzen oder anhängen, leerer Wert entfernt sie
    grep -v "^$1=" .env > .env.neu || true
    [ -z "$2" ] || printf '%s=%s\n' "$1" "$2" >> .env.neu
    mv -f .env.neu .env
}
frage() {  # Eingabetaste übernimmt die Vorgabe in Klammern, ein Minus löscht sie
    printf '%s [%s]: ' "$1" "$2"
    IFS= read -r antwort || antwort=
    [ -n "$antwort" ] || antwort=$2
    [ "$antwort" != - ] || antwort=
}
# Die Werte landen in .env und in der Compose-Datei: nur erwartete Zeichen
nur() { case "$antwort" in *[!$1]*|"") abbruch "$2" ;; esac; }
ja() { case "$antwort" in j|J|ja|Ja) return 0 ;; *) return 1 ;; esac; }

dateien=$(wert COMPOSE_FILE)
case "$dateien" in *probe*) abbruch "Diese .env gehört zu einer Probe der Wiederherstellung." ;; esac
profile=,$(wert COMPOSE_PROFILES),

echo "
== Erreichbarkeit =="
frage "Adresse, die alle im Browser eingeben (Name oder IPv4, ohne https://)" "$(wert FEE_ADRESSE)"
nur 'A-Za-z0-9.-' "Die Adresse fehlt oder enthält unerlaubte Zeichen."
setze FEE_ADRESSE "$antwort"
frage "Erlaubte Netze, mit Komma getrennt (z. B. 192.168.1.0/24)" "$(wert FEE_TRUSTED_NETS)"
nur '0-9./,' "Die Netze fehlen oder enthalten unerlaubte Zeichen."
setze FEE_TRUSTED_NETS "$antwort"
for port in HTTPS:443 HTTP:80; do
    alt=$(wert "FEE_${port%:*}_PORT")
    frage "${port%:*}-Port (der einzige Zugang von außen ist Caddy)" "${alt:-${port#*:}}"
    nur '0-9' "Der Port muss eine Zahl sein."
    setze "FEE_${port%:*}_PORT" "$antwort"
done
frage "Nur über diese IPv4-Adresse des Geräts erreichbar (leer = alle, - = entfernen)" "$(wert FEE_LAN_IP)"
[ -z "$antwort" ] || nur '0-9.' "Das ist keine IPv4-Adresse."
setze FEE_LAN_IP "$antwort"

echo "
== Zusatzdienste ==
Paperless-ngx: 1 = ohne
               2 = mitgeliefert (mit E-Rechnungs-Plugin, wird auf diesem Gerät gebaut)
               3 = vorhandener Paperless-Container auf diesem Gerät"
fremd=$(wert FEE_PAPERLESS_CONTAINER)
vorgabe=1
case "$profile" in *,paperless,*) vorgabe=2 ;; esac
[ -z "$fremd" ] || vorgabe=3
frage "Auswahl" "$vorgabe"
paperless=$antwort
neu=
case "$paperless" in
    1) fremd= ;;
    2) fremd=; neu=paperless ;;
    3) frage "Name des Containers (Spalte NAMES in: docker ps)" "$fremd"
       nur 'A-Za-z0-9_.-' "Der Name fehlt oder enthält unerlaubte Zeichen."
       fremd=$antwort ;;
    *) abbruch "Bitte 1, 2 oder 3 eingeben." ;;
esac
setze FEE_PAPERLESS_CONTAINER "$fremd"

vorgabe=n
case "$profile" in *,ki-lokal,*) vorgabe=j ;; esac
frage "Lokale KI auf diesem Gerät mitstarten (braucht rund 5 GB Arbeitsspeicher)? j/n" "$vorgabe"
ki_lokal=
! ja || { neu=${neu:+$neu,}ki-lokal; ki_lokal=1; }
setze COMPOSE_PROFILES "$neu"

vorgabe=n
case "$dateien" in *docker-compose.ki.yml*) vorgabe=j ;; esac
echo "KI auf einem anderen Rechner oder in der Cloud: FEE-Agent erreicht dann auch das Internet,
das Kanzleinetz und dieses Gerät. Erst docs/INSTALLATION.md lesen."
frage "Verbindungen nach außen erlauben? j/n" "$vorgabe"
neu=docker-compose.yml
! ja || neu=$neu:docker-compose.ki.yml
setze COMPOSE_FILE "$neu:docker-compose.lokal.yml"

echo "
== Speicherort =="
projekt=$(wert COMPOSE_PROJECT_NAME)
projekt=${projekt:-fee-kanzlei}
ordner=$(wert FEE_ORDNER)
if docker volume inspect "${projekt}_fee-daten" > /dev/null 2>&1; then
    # Sonst böte Compose an, das Volume neu anzulegen, und die Daten wären weg
    echo "Es gibt schon Daten (${ordner:-Docker-Volumes}). Der Speicherort bleibt, wie er ist.
Ein Umzug geht nur über Sicherung und Wiederherstellung (docs/SICHERUNG.md)."
else
    echo "Fälle, Datenbank und Paperless-Dateien liegen in Docker-Volumes oder in einem Ordner,
z. B. auf dem Datenträger des NAS. Leer lassen = Docker-Volumes."
    frage "Ordner (vollständiger Pfad, - = Docker-Volumes)" "$ordner"
    ordner=${antwort%/}
    setze FEE_ORDNER "$ordner"
fi
frage "beA-Posteingang: vorhandener Ordner auf diesem Gerät (leer = keiner, - = entfernen)" "$(wert FEE_BEA_ORDNER)"
setze FEE_BEA_ORDNER "${antwort%/}"
echo "Ziel für automatische Sicherungen, z. B. das eingehängte NAS. Erst docs/SICHERUNG.md lesen."
frage "Ordner (leer = keiner, - = entfernen)" "$(wert FEE_SICHERUNG_ORDNER)"
setze FEE_SICHERUNG_ORDNER "${antwort%/}"

# Mit mehr Kernen als das Gerät hat, startet Docker den Dienst nicht (kleine NAS)
kerne=$(nproc 2> /dev/null) || kerne=2
[ "$kerne" -ge 2 ] || [ -n "$(wert FEE_CPUS)" ] || setze FEE_CPUS 1
[ -z "$ki_lokal" ] || [ "$kerne" -ge 4 ] || [ -n "$(wert FEE_KI_CPUS)" ] || setze FEE_KI_CPUS "$kerne"

sh docker/lokal.sh  # prüft die Pfade
for o in "$(wert FEE_BEA_ORDNER)" "$(wert FEE_SICHERUNG_ORDNER)"; do
    [ -z "$o" ] || [ -d "$o" ] || abbruch "Den Ordner $o gibt es nicht. Er muss Benutzer 1000 gehören."
done
if [ -n "$ordner" ]; then
    # Eigentümer und Rechte setzt Docker beim ersten Start wie bei einem neuen Volume
    for teil in fee-daten paperless-daten paperless-dokumente; do mkdir -p "$ordner/$teil"; done
fi
docker compose config -q || abbruch "Docker lehnt die Einstellungen ab (siehe oben). Es wurde nichts gestartet."

echo "
== Abbilder ==
1 = fertig von GitHub laden
2 = auf diesem Gerät bauen (dauert länger)"
frage "Auswahl" 1
if [ "$antwort" = 1 ] && docker compose pull caddy fee-agent; then
    :
else
    [ "$antwort" != 1 ] || echo "Das Laden ging nicht. Die Abbilder werden hier gebaut."
    docker compose build caddy fee-agent
fi
# Paperless mit Plugin wird nicht fertig angeboten (Lizenzen: docker/paperless/README.md)
[ "$paperless" != 2 ] || docker compose build paperless

adresse=$(wert FEE_ADRESSE)
port=$(wert FEE_HTTPS_PORT)
[ "$port" = 443 ] || adresse=$adresse:$port

echo "
== Start =="
frage "Jetzt starten? j/n" j
if ! ja; then
    echo "
Eingerichtet, nichts gestartet. Weiter mit:"
    [ -z "$ki_lokal" ] || echo "  docker/ki-modell.sh    (lädt das Modell, rund 2 GB)"
    echo "  docker compose up -d --wait"
    [ "$paperless" = 1 ] || echo "  docker/paperless-verbinden.sh"
    echo "  docker compose exec fee-agent python -m feeagent.konto NAME    (erster Admin)
Danach Zertifikat und Adressen prüfen: docs/INSTALLATION.md"
    exit 0
fi
[ -z "$ki_lokal" ] || sh docker/ki-modell.sh
docker compose up -d --wait || abbruch "Der Start ging nicht. Prüfen: docker compose ps und docker compose logs"
[ "$paperless" = 1 ] || sh docker/paperless-verbinden.sh \
    || echo "Paperless ist noch nicht verbunden. Später noch einmal: docker/paperless-verbinden.sh"

echo "
Ein Admin-Konto ist für die erste Anmeldung nötig. Das Passwort wird zweimal verdeckt abgefragt.
Gibt es schon eins, einfach die Eingabetaste drücken."
frage "Name des ersten Admins (leer = überspringen)" ""
[ -z "$antwort" ] || docker compose exec fee-agent python -m feeagent.konto "$antwort" \
    || echo "Das Konto wurde nicht angelegt. Später: docker compose exec fee-agent python -m feeagent.konto NAME"

# Zertifikat der eigenen CA für die Geräte. Mit eigenem Zertifikat (FEE_CADDY_TLS) entfällt das.
if [ -z "$(wert FEE_CADDY_TLS)" ]; then
    docker compose exec -T caddy cat /data/caddy/pki/authorities/local/root.crt > fee-ca.crt.neu 2> /dev/null || true
    if [ -s fee-ca.crt.neu ]; then
        mv -f fee-ca.crt.neu fee-ca.crt
        chmod 644 fee-ca.crt
        echo "
Zertifikat der CA: $PWD/fee-ca.crt
Auf jedem Gerät als vertrauenswürdige Stammzertifizierungsstelle einrichten und vorher den
ganzen Fingerabdruck vergleichen (docs/INSTALLATION.md):"
        openssl x509 -in fee-ca.crt -noout -fingerprint -sha256 2> /dev/null \
            || echo "  openssl x509 -in fee-ca.crt -noout -fingerprint -sha256    (openssl fehlt auf diesem Gerät)"
    else
        rm -f fee-ca.crt.neu
        echo "Das Zertifikat der CA ließ sich noch nicht lesen. Später: docs/INSTALLATION.md, Abschnitt Zertifikat"
    fi
fi
echo "
FEE-Agent läuft: https://$adresse
Erst das Zertifikat einrichten und die Adressen prüfen (docs/INSTALLATION.md), vorher auf
keinem Gerät anmelden."
