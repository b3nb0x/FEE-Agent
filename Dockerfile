FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

# System-Tools für OCR/Dokumente und Sicherungen
RUN apt-get update -qq && apt-get install -y -q --no-install-recommends \
        gnupg poppler-utils tesseract-ocr tesseract-ocr-deu libreoffice-core \
        libreoffice-writer libreoffice-calc \
    && rm -rf /var/lib/apt/lists/*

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
    HOME=/tmp \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
# Mandatsdaten + DB liegen im Volume /data – nicht in der Cloud, nicht im Container
VOLUME ["/data"]
EXPOSE 8765
USER fee

# 403 heißt: Der Server läuft, und die Netzsperre weist den Container selbst ab
HEALTHCHECK --interval=60s --timeout=10s --start-period=60s --start-interval=2s CMD ["python", "-c", \
    "import http.client as h, os; c = h.HTTPConnection(os.environ['FEE_BIND'], int(os.environ['FEE_AGENT_PORT']), timeout=5); c.request('GET', '/'); raise SystemExit(c.getresponse().status not in (200, 403))"]
CMD ["python", "-m", "feeagent.server"]
