"""Läuft im Paperless-Container, gestartet von docker/paperless-verbinden.sh.

Legt das Feld „FEE-ID“ und den eingeschränkten Nutzer samt Token an und gibt sie als eine
Zeile JSON aus. Geht direkt über Django, deshalb braucht es kein Admin-Passwort. Vorhandenes
wird nur übernommen, wenn es genau passt, sonst wird nichts geändert.
"""
import hashlib
import json
import os
import sys

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "paperless.settings")
django.setup()

from django.contrib.auth.models import Permission, User  # noqa: E402
from django.db import transaction  # noqa: E402
from documents.models import CustomField  # noqa: E402
from rest_framework.authtoken.models import Token  # noqa: E402

NUTZER, FELD = "fee-agent", "FEE-ID"
RECHTE = {"view_document", "add_document", "delete_document", "view_customfield",
          "view_paperlesstask"}


class Abbruch(Exception):
    pass


def nutzer_pruefen(u: User) -> None:
    rechte = set(u.user_permissions.values_list("content_type__app_label", "codename"))
    if u.is_superuser or u.is_staff or not u.is_active or u.groups.exists() \
            or u.has_usable_password() or rechte != {("documents", r) for r in RECHTE}:
        raise Abbruch(f"In Paperless gibt es schon einen anderen Nutzer „{NUTZER}“ oder seine "
                      "Rechte wurden geändert. Es wurde nichts geändert. Bitte erst klären, "
                      "woher er kommt.")


def einrichten() -> dict:
    with transaction.atomic():
        felder = list(CustomField.objects.filter(name__iexact=FELD))
        nutzer = User.objects.filter(username__iexact=NUTZER).first()
        if len(felder) > 1 or any(f.name != FELD or f.data_type != "string" for f in felder):
            raise Abbruch(f"In Paperless gibt es schon ein anderes Feld „{FELD}“. "
                          "Es wurde nichts geändert.")
        if nutzer:
            if nutzer.username != NUTZER:
                raise Abbruch(f"Der Name „{NUTZER}“ ist in Paperless schon vergeben.")
            nutzer_pruefen(nutzer)
        elif felder and felder[0].fields.exists():
            raise Abbruch(f"Das Feld „{FELD}“ wird in Paperless schon benutzt, aber der Nutzer "
                          f"„{NUTZER}“ fehlt. Es wurde nichts geändert.")
        feld = felder[0] if felder else CustomField.objects.create(name=FELD, data_type="string")
        if not nutzer:
            nutzer = User(username=NUTZER)
            nutzer.set_unusable_password()  # Anmeldung nur mit dem Token
            nutzer.save()
            rechte = Permission.objects.filter(content_type__app_label="documents",
                                               codename__in=RECHTE)
            nutzer.user_permissions.set(rechte)
            nutzer_pruefen(nutzer)
        nutzer.refresh_from_db()
        token, _ = Token.objects.get_or_create(user=nutzer)
        # Gehört fest zu diesem Nutzer in dieser Datenbank, auch mit neuem Token
        kennung = hashlib.sha256(
            f"{nutzer.pk}|{nutzer.date_joined.isoformat()}".encode()).hexdigest()[:16]
    return {"kennung": kennung, "nutzer_id": nutzer.pk, "feld_id": feld.pk, "token": token.key}


try:
    print(json.dumps(einrichten()))
except Abbruch as e:
    sys.exit(f"Abbruch: {e}")
