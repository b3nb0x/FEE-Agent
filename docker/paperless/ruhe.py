"""Läuft im Paperless-Container, gestartet von docker/sichern.sh.

Wartet, bis Paperless nichts mehr bearbeitet. Es wird nur gelesen. Aufruf: ruhe.py SEKUNDEN.

Der Stand in der Paperless-Datenbank zählt bewusst nicht: Nach einem Absturz bleibt die gerade
bearbeitete Aufgabe dort für immer offen. Sie gibt es dann weder in Valkey noch beim Worker.
Reservierte Aufgaben liegen dagegen weiter in Valkey („unacked“) und laufen später noch.
"""
import os
import sys
import time

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "paperless.settings")
django.setup()

from paperless.celery import app  # noqa: E402

ZEIT_S = 2  # so lange wartet jede Abfrage auf Antworten


def offen() -> bool | None:
    """Gibt es offene Aufgaben? None = der Worker antwortet nicht.

    Die Reihenfolge folgt dem Weg einer Aufgabe: Warteschlange, reserviert, in Arbeit. Sonst
    könnte eine zwischen zwei Abfragen weiterrücken und fehlen.
    """
    with app.connection_for_read() as verbindung:
        kanal = verbindung.default_channel
        summe = kanal._size(app.conf.task_default_queue) + kanal.client.hlen(kanal.unacked_key)
    for abfrage in ("reserved", "active"):
        antwort = getattr(app.control.inspect(timeout=ZEIT_S), abfrage)()
        if not antwort:
            return None
        summe += sum(map(len, antwort.values()))
    return summe > 0


bis, ruhig = time.monotonic() + int(sys.argv[1]), 0
while ruhig < 2:  # zweimal, weil eine Aufgabe beim Beenden eine neue anlegen kann
    try:
        stand = offen()
    except Exception as e:  # noqa: BLE001 – z. B. Valkey nicht erreichbar
        sys.exit(f"Valkey oder der Worker ist nicht erreichbar ({type(e).__name__}).")
    ruhig = ruhig + 1 if stand is False else 0
    if ruhig < 2 and time.monotonic() > bis:
        sys.exit("Der Worker antwortet nicht." if stand is None else
                 "Zeit abgelaufen. Paperless hat noch offene Aufgaben.")
    if not ruhig:
        time.sleep(1)
