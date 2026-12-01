"""Funktionsprüfung für Docker: Antwortet der Server, und ist die Datenbank lesbar?

Gibt nichts aus. Läuft als eigener Prozess, deshalb braucht es dafür keine offene Adresse.
"""
import http.client
import os
import sys

from . import db


def gesund() -> bool:
    try:
        c = http.client.HTTPConnection(os.environ["FEE_BIND"],
                                       int(os.environ["FEE_AGENT_PORT"]), timeout=5)
        c.request("GET", "/")
        # 403 heißt: Der Server läuft, und die Netzsperre weist den Container selbst ab
        return c.getresponse().status in (200, 403) and db.lesbar()
    except (OSError, http.client.HTTPException):
        return False


if __name__ == "__main__":
    sys.exit(not gesund())
