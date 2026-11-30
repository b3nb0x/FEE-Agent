#!/bin/sh
# Selbstsigniertes HTTPS-Zertifikat (397 Tage) für das lokale Netz erzeugen.
# Aufruf: ./tls.sh <LAN-IP>   – bei neuer IP oder Ablauf erneut ausführen.
set -eu
IP="${1:?Aufruf: ./tls.sh <LAN-IP>}"
DIR="${FEE_TLS_DIR:-$HOME/.config/fee-agent/tls}"
umask 077
mkdir -p "$DIR"
TMP=$(mktemp -d "$DIR/.neu.XXXXXX")
trap 'rm -f "$TMP/key.pem" "$TMP/cert.pem"; rmdir "$TMP"' EXIT
openssl req -x509 -newkey rsa:3072 -nodes -sha256 -days 397 \
    -keyout "$TMP/key.pem" -out "$TMP/cert.pem" -subj "/CN=FEE-Agent" \
    -addext "subjectAltName=IP:$IP,DNS:$(hostname),DNS:localhost,IP:127.0.0.1" \
    -addext "basicConstraints=critical,CA:FALSE" \
    -addext "extendedKeyUsage=serverAuth" 2>/dev/null
openssl x509 -in "$TMP/cert.pem" -noout -checkip "$IP" | grep -q 'does match'
mv "$TMP/key.pem" "$DIR/key.pem"
mv "$TMP/cert.pem" "$DIR/cert.pem"
echo "Zertifikat: $DIR/cert.pem"
openssl x509 -in "$DIR/cert.pem" -noout -enddate -fingerprint -sha256
