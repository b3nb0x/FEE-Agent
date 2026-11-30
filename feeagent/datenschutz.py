"""Datenschutzhinweis (Art. 13 DSGVO) für das öffentliche Anfrageformular.

Ohne freigegebene Fassung ist das Formular aus. Ob der Text rechtlich stimmt,
prüft FEE-Agent nicht.
"""
import json
import threading

from . import db

# Anfrage, Freigabe und Abschalten laufen nacheinander. So entsteht keine Anfrage
# zu einem Hinweis, der gerade abgelöst oder abgeschaltet wurde.
# shortcut: gilt nur in einem Serverprozess. Bei mehreren müssten Prüfung und
# Anlegen in einer gemeinsamen Datenbank-Transaktion laufen.
sperre = threading.Lock()

MAX_TEXT = 50_000
AUS = ("Online-Anfragen sind derzeit nicht möglich. "
       "Bitte nimm direkt Kontakt mit der Kanzlei auf.")
STAMMDATEN = {"name": "Kanzleiname", "strasse": "Straße und Nr.", "plz": "PLZ",
              "ort": "Ort", "telefon": "Telefon", "email": "E-Mail"}

# Enthält nur, was die Software tut oder im Gesetz steht. Alles andere ist Platzhalter.
_VORLAGE = """\
[[ENTWURF: Vor der Verwendung rechtlich prüfen lassen, alle Platzhalter ersetzen und diese Zeile löschen]]

Datenschutzhinweis für Online-Mandatsanfragen (Art. 13 DSGVO)
Stand: [[Datum eintragen]]

1. Verantwortliche Stelle und Kontakt
{name}
{strasse}
{plz} {ort}
Telefon: {telefon}
E-Mail: {email}
[[Verantwortliche Stelle und gegebenenfalls Vertretung prüfen und ergänzen]]

2. Datenschutzbeauftragte Person
[[Kontaktdaten eintragen oder Abschnitt streichen, wenn es keine gibt]]

3. Welche Daten wir wofür verarbeiten
- Dein Name, deine E-Mail-Adresse und/oder Telefonnummer und dein Anliegen, um deine Anfrage zu bearbeiten. Dazu speichern wir den Zeitpunkt der Anfrage und die Nummer dieses Hinweises.
- Deine IP-Adresse, um Anfragen auf fünf pro Stunde und Gerät zu begrenzen. Dafür liegt sie im Arbeitsspeicher. Einträge, die älter als eine Stunde sind, werden bei der nächsten Prüfung einer Anfrage oder beim Neustart entfernt.
- Technische Protokolle: [[Inhalt und Zweck eintragen, z. B. von Server, Proxy oder Firewall]]
[[Weitere Zwecke prüfen und ergänzen]]

Bitte gib nur an, was für deine Anfrage nötig ist. Schreibe besonders sensible Angaben, zum Beispiel zu deiner Gesundheit oder zu Straftaten, nur, wenn sie dafür nötig sind. Nenne auch andere Personen nur, wenn es nötig ist.

4. Rechtsgrundlagen
[[Rechtsgrundlage für jeden Zweck eintragen, bei berechtigten Interessen auch diese nennen. Besonders sensible Daten, Daten über Straftaten und Daten anderer Personen berücksichtigen]]

5. Empfänger
[[Empfänger oder Kategorien von Empfängern eintragen, z. B. Dienstleister. Auch eingesetzte KI-, Archiv- und Sicherungsdienste prüfen]]

6. Übermittlung in Länder außerhalb der EU und des EWR oder an internationale Organisationen
[[Prüfen und eintragen, ob das geschieht. Wenn ja: Länder, Grundlage, Garantien und wo man eine Kopie erhält]]

7. Wie lange wir die Daten speichern
- Anfragen, aus denen kein Mandat entsteht: [[Dauer oder Kriterien eintragen]]
- Anfragen, aus denen ein Mandat entsteht: [[Dauer oder Kriterien eintragen]]
- Protokolle: [[Dauer oder Kriterien eintragen]]
- Sicherungen: [[Dauer oder Kriterien eintragen]]

8. Welche Angaben nötig sind
Im Formular sind dein Name, dein Anliegen und eine E-Mail-Adresse oder Telefonnummer Pflicht. Ohne diese Angaben lässt sich die Anfrage nicht absenden. Eine der beiden Kontaktangaben genügt.
[[Prüfen und eintragen, ob die Angaben gesetzlich oder vertraglich vorgeschrieben oder für einen Vertragsschluss nötig sind]]
Du musst das Formular nicht nutzen. Anderer Kontaktweg: [[Kontaktweg eintragen]]

9. Deine Rechte
Unter den gesetzlichen Voraussetzungen hast du das Recht auf Auskunft (Art. 15 DSGVO), Berichtigung (Art. 16), Löschung (Art. 17), Einschränkung der Verarbeitung (Art. 18) und Datenübertragbarkeit (Art. 20).
Beruht eine Verarbeitung auf deiner Einwilligung, kannst du sie jederzeit widerrufen. Die Verarbeitung bis zum Widerruf bleibt rechtmäßig.
[[Einschränkungen prüfen, z. B. durch die anwaltliche Verschwiegenheit]]

10. WIDERSPRUCHSRECHT (ART. 21 DSGVO)
Beruht eine Verarbeitung auf Art. 6 Abs. 1 Buchst. e oder f DSGVO, kannst du ihr aus Gründen, die sich aus deiner besonderen Situation ergeben, jederzeit widersprechen. Einer Verarbeitung für Direktwerbung kannst du jederzeit ohne Begründung widersprechen.
[[Prüfen, ob und für welche Verarbeitung das gilt]]

11. Beschwerde
Du kannst dich bei einer Datenschutz-Aufsichtsbehörde beschweren, insbesondere dort, wo du wohnst oder arbeitest oder wo der mögliche Verstoß passiert ist.
[[Zuständige Aufsichtsbehörde und Kontaktdaten eintragen]]

12. Automatisierte Entscheidungen
[[Prüfen und eintragen, ob es automatisierte Entscheidungen einschließlich Profiling nach Art. 22 DSGVO gibt. Wenn ja: Logik, Tragweite und Folgen beschreiben]]
"""


def vorlage() -> str:
    k = db.kanzlei()
    return _VORLAGE.format(**{f: k.get(f) or f"[[{titel} eintragen]]"
                              for f, titel in STAMMDATEN.items()})


def hindernis(text: str) -> str:
    """Grund, warum der Text nicht freigegeben werden darf ("" = keiner)."""
    if not any(z.isalnum() for z in text):
        return "Der Text ist leer"
    if "[[" in text or "]]" in text:
        return "Der Text enthält noch Platzhalter in [[ ]]"
    return ""


def stammdaten_geaendert() -> list:
    """Kanzleidaten, die sich seit der letzten Freigabe geändert haben."""
    alt = json.loads(db.get_settings({}).get("datenschutz_kanzlei", "{}"))
    neu = db.kanzlei()
    return [titel for f, titel in STAMMDATEN.items() if alt.get(f, "") != neu.get(f, "")]
