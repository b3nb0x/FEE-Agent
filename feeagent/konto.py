"""Admin anlegen oder sein vergessenes Passwort ersetzen, auch im laufenden Betrieb.

Nur auf dem Server, unter demselben Konto wie FEE-Agent:
    python -m feeagent.konto NAME
"""
import argparse
import getpass
import sys
import warnings

from . import auth, db


def _passwort_fragen() -> str:
    with warnings.catch_warnings():
        # Ohne Terminal wäre die Eingabe sichtbar
        warnings.simplefilter("error", getpass.GetPassWarning)
        neu = getpass.getpass("Neues Passwort (mindestens 12 Zeichen): ")
        auth.passwort_pruefen(neu)
        if getpass.getpass("Passwort wiederholen: ") != neu:
            raise auth.PasswortFehler("Die Passwörter sind verschieden.")
    return neu


def main(argumente: list | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m feeagent.konto", description=
                                "Admin anlegen oder sein Passwort ersetzen. Das Passwort wird abgefragt.")
    p.add_argument("name", metavar="NAME")
    name = p.parse_args(argumente).name
    kein_admin = f"„{name}“ ist kein Admin. Ein Admin kann das Passwort in der Verwaltung zurücksetzen."
    print(f"Datenbank: {db.DB_PATH}")
    db.init()  # zuerst alte users.json übernehmen, das geht nur bei leerer Nutzerliste
    konto = db.konto(name) if name.isprintable() else None
    if konto and konto["role"] != "admin":
        print(kein_admin, file=sys.stderr)
        return 1
    if not konto and not auth.name_ok(name):
        print("Im Namen sind nur Buchstaben, Ziffern und . _ @ - erlaubt.", file=sys.stderr)
        return 1
    print(f"Neues Passwort für den vorhandenen Admin „{name}“." if konto
          else f"„{name}“ gibt es noch nicht und wird als neuer Admin angelegt.")
    try:
        neu = _passwort_fragen()
    except auth.PasswortFehler as e:
        print(f"Nichts geändert. {e}", file=sys.stderr)
        return 1
    except getpass.GetPassWarning:
        print("Nichts geändert. Das Passwort lässt sich nur in einem Terminal verdeckt eingeben "
              "(Docker: ohne -T).", file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\nAbgebrochen, nichts geändert.", file=sys.stderr)
        return 1
    if not db.admin_setzen(name, auth.passwort_hash(neu)):
        print(kein_admin, file=sys.stderr)
        return 1
    db.audit("Server-Befehl", "passwort-zuruecksetzen" if konto else "nutzer-registrieren",
             "", name if konto else f"{name}: admin")
    print("Gespeichert. Bisherige Sitzungen dieses Kontos sind beendet.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
