"""Unterschriften im Fall: Codes, Begrenzung der Versuche, Bildprüfung und Textgerüste.

Keine qualifizierte elektronische Signatur und kein Identitätsnachweis.
Hat nie etwas mit der Freigabe von Cloud-KI zu tun.
"""
import base64
import binascii
import hashlib
import re
import secrets
import struct
import threading
import time
import zlib

from . import db
from .schluessel import ZEICHEN

ARTEN = {"kenntnis": "Empfangsbestätigung", "einwilligung": "Einwilligung",
         "schweigepflicht": "Entbindung von der Schweigepflicht"}

CODE_GILT_S = 15 * 60
FENSTER_S, JE_GERAET = 300, 10
FENSTER_ALLE_S, ALLE = 60, 100

# Muss zur Zeichenfläche in web/static/js/unterschrift.js passen
BREITE, HOEHE = 600, 200
MAX_BILD = 200 * 1024
MIN_PUNKTE = 60


class UnterschriftFehler(ValueError):
    """Meldung für die unterschreibende Person, ohne Einzelheiten."""


# ---------------------------------------------------------------- Codes

def code_erzeugen() -> str:
    """12 von 31 eindeutigen Zeichen: über 59 Bit Zufall."""
    z = "".join(secrets.choice(ZEICHEN) for _ in range(12))
    return f"{z[:4]}-{z[4:8]}-{z[8:]}"


def code_hash(code: str) -> str:
    return hashlib.sha256(re.sub(r"[\s-]", "", code).upper().encode()).hexdigest()


_versuche: dict = {}  # ip -> Zeitpunkte falscher oder laufender Versuche
_lock = threading.Lock()


def versuch_beginnen(ip: str) -> float | None:
    """Zählt vor der Prüfung, sonst kämen parallele Versuche durch. None = zu viele.

    Die Grenze für alle Geräte gilt nur eine Minute: Sie bremst, sperrt die Kanzlei
    aber nicht lange aus.
    """
    with _lock:
        jetzt = time.monotonic()
        for geraet, zeiten in list(_versuche.items()):
            if neu := [t for t in zeiten if t > jetzt - FENSTER_S]:
                _versuche[geraet] = neu
            else:
                del _versuche[geraet]
        if len(_versuche.get(ip, [])) >= JE_GERAET or \
                sum(t > jetzt - FENSTER_ALLE_S for z in _versuche.values() for t in z) >= ALLE:
            return None
        _versuche.setdefault(ip, []).append(jetzt)
        return jetzt


def versuch_gueltig(ip: str, zeit: float) -> None:
    """Richtige Codes zählen nicht als Versuch."""
    with _lock:
        if zeit in _versuche.get(ip, []):
            _versuche[ip].remove(zeit)


# ---------------------------------------------------------------- Bild

def _stuecke(png: bytes) -> tuple:
    """(IHDR, IDAT-Daten). Prüft Aufbau und jede Prüfsumme."""
    if len(png) > MAX_BILD or not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError
    pos, namen, kopf, daten = 8, [], b"", []
    while pos < len(png):
        laenge, name = struct.unpack(">I4s", png[pos:pos + 8])
        inhalt = png[pos + 8:pos + 8 + laenge]
        (crc,) = struct.unpack(">I", png[pos + 8 + laenge:pos + 12 + laenge])
        if crc != zlib.crc32(name + inhalt):
            raise ValueError
        pos += 12 + laenge
        if name == b"IHDR":
            kopf = inhalt
        elif name == b"IDAT":
            daten.append(inhalt)
        elif name != b"IEND" and not name[0] & 32:  # unbekannt und für das Bild nötig
            raise ValueError
        namen.append(name)  # Zusatzangaben (tEXt, eXIf …) werden nie übernommen
        if name == b"IEND":
            break
    if pos != len(png) or namen[0] != b"IHDR" or namen.count(b"IHDR") != 1 or \
            namen[-1] != b"IEND" or inhalt or not daten:
        raise ValueError
    return kopf, b"".join(daten)


def _entfiltern(roh: bytes, zeile: int, bpp: int) -> list:
    zeilen, oben = [], bytearray(zeile)
    for start in range(0, len(roh), zeile + 1):
        art, akt = roh[start], bytearray(roh[start + 1:start + 1 + zeile])
        if art > 4:
            raise ValueError
        for i in range(zeile) if art else ():
            links = akt[i - bpp] if i >= bpp else 0
            if art == 1:
                wert = links
            elif art == 2:
                wert = oben[i]
            elif art == 3:
                wert = (links + oben[i]) // 2
            else:
                ecke = oben[i - bpp] if i >= bpp else 0
                p = links + oben[i] - ecke
                wert = min((links, oben[i], ecke), key=lambda w: abs(p - w))
            akt[i] = (akt[i] + wert) & 255
        zeilen.append(akt)
        oben = akt
    return zeilen


def _png(zeilen: list) -> bytes:
    def stueck(name: bytes, inhalt: bytes) -> bytes:
        return struct.pack(">I", len(inhalt)) + name + inhalt + \
            struct.pack(">I", zlib.crc32(name + inhalt))
    return (b"\x89PNG\r\n\x1a\n"
            + stueck(b"IHDR", struct.pack(">IIBBBBB", BREITE, HOEHE, 1, 0, 0, 0, 0))
            + stueck(b"IDAT", zlib.compress(b"".join(b"\0" + z for z in zeilen), 9))
            + stueck(b"IEND", b""))


def bild_pruefen(text: str) -> bytes:
    """PNG streng prüfen und nur aus seinen Bildpunkten schwarz-weiß neu aufbauen."""
    try:
        kopf, daten = _stuecke(base64.b64decode(text, validate=True))
        breite, hoehe, tiefe, farbe, *rest = struct.unpack(">IIBBBBB", kopf)
        if (breite, hoehe, tiefe, rest) != (BREITE, HOEHE, 8, [0, 0, 0]) or farbe not in (2, 6):
            raise ValueError
        bpp = 3 if farbe == 2 else 4
        soll = (BREITE * bpp + 1) * HOEHE
        z = zlib.decompressobj()
        roh = z.decompress(daten, soll + 1)  # nie mehr entpacken als nötig
        if len(roh) != soll or not z.eof or z.unused_data or z.unconsumed_tail:
            raise ValueError
        zeilen = _entfiltern(roh, BREITE * bpp, bpp)
    except (ValueError, struct.error, zlib.error, binascii.Error, IndexError):
        raise UnterschriftFehler("Das Bild der Unterschrift ist ungültig") from None
    punkte, neu = 0, []
    for zeile in zeilen:
        bits = 0
        for i in range(0, len(zeile), bpp):
            hell = (zeile[i] * 299 + zeile[i + 1] * 587 + zeile[i + 2] * 114) // 1000
            deckung = zeile[i + 3] if bpp == 4 else 255
            weiss = hell * deckung + 255 * (255 - deckung) >= 128 * 255
            bits = bits << 1 | weiss
            punkte += not weiss
        neu.append(bits.to_bytes(BREITE // 8, "big"))
    if not MIN_PUNKTE <= punkte <= BREITE * HOEHE // 2:
        raise UnterschriftFehler("Bitte in das Feld unterschreiben")
    return _png(neu)


def gleicher_name(a: str, b: str) -> bool:
    return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


# ---------------------------------------------------------------- Textgerüste

_ENTWURF = "[[ENTWURF: Rechtlich prüfen lassen, alle Platzhalter ersetzen und diese Zeile löschen]]\n\n"
_GERUEST = _ENTWURF + "\n".join(f"[[{t}]]" for t in (
    "Nur ein einziger Zweck. Für jeden weiteren Zweck einen eigenen Text anlegen",
    "Wer erklärt wem gegenüber was?", "Zweck", "Welche Daten oder Informationen?",
    "Empfänger", "Angaben zur Freiwilligkeit", "Folgen, wenn nicht unterschrieben wird",
    "Widerruf: wie, bei wem und mit welchen Folgen")) + "\n"


def vorlagen() -> dict:
    """Nur Platzhalter. Für Empfangsbestätigungen auf Wunsch der aktuelle Datenschutzhinweis."""
    hinweis = db.datenschutz_aktiv()
    return {"einwilligung": _GERUEST, "schweigepflicht": _GERUEST,
            "kenntnis": _ENTWURF + "[[Der Hinweis für Online-Anfragen deckt vielleicht nicht das "
            "ganze Mandat ab: Text eigens prüfen und ergänzen]]\n\n"
            + (hinweis["text"] if hinweis else "[[Vollständigen Datenschutzhinweis einfügen]]\n")}
