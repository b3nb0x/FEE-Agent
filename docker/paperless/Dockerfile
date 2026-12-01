# Paperless mit E-Rechnungs-Plugin. Herkunft und Lizenzen: README.md in diesem Ordner.
FROM ghcr.io/paperless-ngx/paperless-ngx:3.5.1@sha256:8508853b8a0f8394074260957d0be186c8c64f346973b24a7583de4580f306b9
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends default-jre-headless fop >/dev/null && rm -rf /var/lib/apt/lists/*
COPY anforderungen.txt /tmp/
RUN pip install --no-cache-dir --no-deps --only-binary :all: --require-hashes -r /tmp/anforderungen.txt
# Pflicht: Ohne die Korrektur liest das Plugin über präparierte Rechnungen fremde Dateien
COPY --chmod=755 korrigieren.py pr14-doctype.patch /opt/fee-korrektur/
RUN --network=none python3 -B /opt/fee-korrektur/korrigieren.py
