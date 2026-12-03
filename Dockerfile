FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

# System-Tools für OCR/Dokumente und Sicherungen. tzdata: ohne /usr/share/zoneinfo gälte trotz TZ
# weiter UTC, und Rechnungsdatum und „heute fällig“ kippten bis zu zwei Stunden zu spät.
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends \
        gnupg poppler-utils tesseract-ocr tesseract-ocr-deu libreoffice-core \
        libreoffice-writer libreoffice-calc openjdk-21-jre-headless tzdata \
    && rm -rf /var/lib/apt/lists/*

# KoSIT-Validator mit Konfiguration XRechnung (beide Apache-2.0), nur mit passender Prüfsumme.
# Liegen root, also für den Dienst nur lesbar. Neue Version: URL und Prüfsumme zusammen ändern.
RUN python - <<'EOF'
import hashlib, io, urllib.request, zipfile
from pathlib import Path

def laden(url, sha256):
    daten = urllib.request.urlopen(url, timeout=300).read()
    if hashlib.sha256(daten).hexdigest() != sha256:
        raise SystemExit("Falsche Prüfsumme: " + url)
    return daten

ziel = Path("/opt/kosit")
ziel.mkdir()
(ziel / "validator-1.6.3-standalone.jar").write_bytes(laden(
    "https://github.com/itplr-kosit/validator/releases/download/v1.6.3/validator-1.6.3-standalone.jar",
    "799e64befca97d4080e03608c80b85dd5a5ecc5f4ae4f35d1116ec2855b9a7c9"))
zipfile.ZipFile(io.BytesIO(laden(
    "https://github.com/itplr-kosit/validator-configuration-xrechnung/releases/download/v2026-08-31/"
    "xrechnung-3.0.2-validator-configuration-2026-08-31.zip",
    "2530cd107c414511c5d0462ec10f886910395abfca820db82e83d70bf01221a8"))).extractall(ziel / "konf")
EOF
RUN chmod -R u=rwX,go=rX /opt/kosit

# 1000 ist auf vielen Geräten der erste Benutzer. Neue Volumes übernehmen die Rechte von /data.
RUN useradd --uid 1000 --user-group --no-create-home --home-dir /tmp fee \
    && install -d -o fee -g fee -m 700 /data

WORKDIR /app
COPY --chmod=755 docker/anforderungen.txt .
RUN pip install --no-cache-dir --no-deps --only-binary :all: -r anforderungen.txt && pip check

COPY --chmod=755 feeagent ./feeagent
COPY --chmod=755 web ./web
COPY --chmod=755 subagents ./subagents

# FEE_PROXY_IP leer: Ohne die Adresse aus der Compose-Datei startet der Server nicht.
# Sonst ginge die Anmeldung unverschlüsselt durchs Netz.
ENV FEE_AGENT_PORT=8765 \
    FEE_MANDATE_DIR=/data/mandate \
    FEE_DB_PATH=/data/config/feeagent.db \
    FEE_BEA_INBOX=/bea-inbox \
    FEE_PROXY_IP= \
    FEE_KOSIT_JAR=/opt/kosit/validator-1.6.3-standalone.jar \
    FEE_KOSIT_KONF=/opt/kosit/konf \
    HOME=/tmp \
    TZ=Europe/Berlin \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
# Mandatsdaten + DB liegen im Volume /data – nicht in der Cloud, nicht im Container
VOLUME ["/data"]
EXPOSE 8765
USER fee

HEALTHCHECK --interval=60s --timeout=10s --start-period=60s --start-interval=2s \
    CMD ["python", "-m", "feeagent.gesundheit"]
CMD ["python", "-m", "feeagent.server"]
