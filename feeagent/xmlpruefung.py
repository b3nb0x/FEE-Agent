"""XML sicher lesen: ohne DTD, Entities und Netz. Rechnet nur, ohne Datei- oder Datenbankzugriff."""
from pathlib import Path
from xml.parsers import expat

MAX_TIEFE = 200
MAX_TEXT = 1_000_000
_ZEICHENSAETZE = ("utf-8", "utf-16", "us-ascii", "iso-8859-1", "iso-8859-15", "windows-1252")
# Diese Formate sind sicher kein XML. Alle anderen Inhalte werden nach DOCTYPE durchsucht.
_BINAER = (b"%PDF-", b"\x89PNG\r\n", b"\xff\xd8\xff", b"GIF8", b"II*\0", b"MM\0*", b"RIFF",
           b"PK\x03\x04", b"\xd0\xcf\x11\xe0")


class XmlFehler(ValueError):
    """Verständlicher Grund, ohne Inhalte der Datei."""


def text(daten: bytes) -> str:
    """Elemente als „Name: Inhalt“. Löst XmlFehler aus, wenn etwas nicht sicher lesbar ist."""
    zeilen: list = []
    stapel: list = []
    laenge = 0

    def ablehnen(*_):
        raise XmlFehler("Die Datei enthält eine DOCTYPE-Angabe")

    def kopf(_version, zeichensatz, _standalone):
        # Andere Zeichensätze, z. B. UTF-7, könnten eine DOCTYPE-Angabe verstecken
        if zeichensatz and zeichensatz.lower() not in _ZEICHENSAETZE:
            raise XmlFehler("Die Datei nutzt einen nicht unterstützten Zeichensatz")

    def abschliessen():
        nonlocal laenge
        name, teile = stapel[-1]
        inhalt = " ".join("".join(teile).split())
        teile.clear()
        # Eingebettete Dateien (Base64) sind kein lesbarer Text
        if inhalt and laenge < MAX_TEXT and not name.endswith("BinaryObject"):
            zeilen.append(f"{name}: {inhalt}"[:MAX_TEXT - laenge])
            laenge += len(zeilen[-1])

    def anfang(name, _attribute):
        if stapel:
            abschliessen()
        if len(stapel) >= MAX_TIEFE:
            raise XmlFehler("Die Datei ist zu tief verschachtelt")
        stapel.append((name.rsplit(":", 1)[-1], []))

    def ende(_name):
        abschliessen()
        stapel.pop()

    p = expat.ParserCreate()
    p.XmlDeclHandler, p.StartDoctypeDeclHandler = kopf, ablehnen
    p.StartElementHandler, p.EndElementHandler = anfang, ende
    p.CharacterDataHandler = lambda t: stapel[-1][1].append(t)
    try:
        p.Parse(daten, True)
    except (expat.ExpatError, ValueError, LookupError) as e:
        if isinstance(e, XmlFehler):
            raise
        raise XmlFehler("Die Datei ist kein gültiges XML") from None
    return "\n".join(zeilen)


def hindernis(name: str, daten: bytes) -> str:
    """Grund, warum die Datei nicht an Paperless darf ("" = keiner).

    Entscheidend ist der Inhalt, denn Paperless achtet nicht auf die Endung. Im Zweifel
    wird abgelehnt: Das E-Rechnungs-Plugin dort hat DOCTYPE-Angaben schon einmal ausgewertet.
    """
    # Ohne Nullbytes ist die Suche auch bei UTF-16 und UTF-32 richtig
    roh = daten.replace(b"\0", b"")
    anfang = roh.lstrip(b"\xef\xbb\xbf\xff\xfe \t\r\n\f\v")
    if Path(name).suffix.lower() == ".xml" or anfang.startswith((b"<", b"\x4c\x6f\xa7\x94")):
        try:
            text(daten)
        except XmlFehler as e:
            return str(e)
    elif not daten.startswith(_BINAER) and b"<!doctype" in roh.lower():
        return "Die Datei enthält eine DOCTYPE-Angabe"
    return ""
