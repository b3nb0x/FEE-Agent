# Paperless mit E-Rechnungs-Plugin

Dieser Ordner ist vom übrigen FEE-Agent getrennt, denn hier gelten andere Lizenzen.

| Teil | Herkunft und Autoren | Lizenz |
|---|---|---|
| Paperless-ngx 3.5.1 (Grundlage, mit Digest) | [paperless-ngx](https://github.com/paperless-ngx/paperless-ngx) | GPL-3.0 |
| `paperless-ngx-erechnung` 0.1.4 (mit Prüfsumme aus PyPI) | [bitbetter GmbH, Moritz Stückler](https://github.com/bitbetterde/paperless-ngx-erechnung) | GPL-3.0-only |
| `pr14-doctype.patch` | [PR #14](https://github.com/bitbetterde/paperless-ngx-erechnung/pull/14), Commit `b4046049489dfdab241aa76478151b8911b7cdde` aus demselben Projekt. Autor: pipamann. Nur die zwei Quelldateien, ohne Tests, sonst unverändert | GPL-3.0-only |
| KoSIT-XSLT im Plugin | [KoSIT](https://github.com/itplr-kosit) | Apache-2.0 (laut Plugin) |
| `saxonche` 12.9.0, Java und Apache FOP | PyPI (Saxonica) und Debian | siehe jeweiliges Paket |
| `Dockerfile`, `korrigieren.py`, `ruhe.py`, `zugang.py` | FEE-Agent | Apache-2.0 |

Der Text der GPL-3.0 steht in [`LICENSE-GPL-3.0`](LICENSE-GPL-3.0). Plugin und Patch kommen
**ohne jede Gewährleistung**. Das Abbild wird nur auf dem eigenen Gerät gebaut. Ob und wie
fertige Abbilder weitergegeben werden dürfen, ist **nicht geklärt**.

**Warum die Korrektur Pflicht ist:** Version 0.1.4 lädt bei einer präparierten Rechnung (XML mit
DOCTYPE) Inhalte aus dem Netz und liest lokale Dateien. Passt der Patch nicht genau, weicht das
Ergebnis ab oder wird eine DOCTYPE-Datei angenommen, bricht der Bau ab (`korrigieren.py`).

**Nur auf amd64 (x86_64) geprüft.** Die Prüfsummen von `saxonche` gelten für Python 3.14 auf
amd64 und arm64 (aarch64). Auf arm64 ist der Bau vorbereitet, aber nicht ausprobiert. Auf
anderen Geräten bricht er ab. Java und FOP haben keine feste
Version, sie kommen beim Bau aus Debian.
