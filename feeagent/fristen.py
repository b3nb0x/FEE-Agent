"""FEE-Agent fristen – automatische Fristen-Erkennung aus Dokumenttexten.

Erkennt absolute Daten ("bis 15.03.2027", "zum 31.12.2026") und relative
gesetzliche Fristen ("innerhalb von 2 Wochen ab Zugang") bezogen auf das
Dokumentdatum (E-Mail-Datum bzw. Upload-Datum).
"""
import re
from calendar import monthrange
from datetime import date, timedelta

RE_DATUM_DE = re.compile(
    r"\b(?:bis\s+(?:zum\s+)?|zum\s+|spätestens\s+(?:am\s+)?|Frist:?\s*(?:bis\s+)?|"
    r"innerhalb\s+von\s+)?(\d{1,2})\.(0?\d|1[0-2])\.(20\d{2})\b", re.I)
RE_DATUM_ISO = re.compile(
    r"\b(?:bis\s+(?:zum\s+)?|zum\s+|spätestens\s+(?:am\s+)?|Frist:?\s*(?:bis\s+)?|"
    r"innerhalb\s+von\s+)?(20\d{2})-(\d{2})-(\d{2})\b", re.I)
# Zweistelliges Jahr ("15.03.27"), aber keine IP-Adressen/Versionsnummern
RE_DATUM_KURZ = re.compile(
    r"(?<![\d.])(\d{1,2})\.(0?[1-9]|1[0-2])\.([2-5]\d)\b(?!\.?\d)")
_ZAHLWORT = {"ein": 1, "eine": 1, "einem": 1, "einen": 1, "einer": 1, "eines": 1,
             "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7,
             "acht": 8, "neun": 9, "zehn": 10, "elf": 11, "zwölf": 12}
RE_RELATIV = re.compile(
    r"\b(?:(?:innerhalb|binnen)(?:\s+von)?(?:\s+einer\s+Frist\s+von)?|Frist\s+von|nach)\s+"
    r"(\d{1,3}|" + "|".join(sorted(_ZAHLWORT, key=len, reverse=True)) + r")\s+"
    r"(Tag|Woche|Monat|Jahr)(?:e[ns]?|n|s)?\b", re.I)

MONAT = {"januar":1,"februar":2,"märz":3,"maerz":3,"april":4,"mai":5,"juni":6,
         "juli":7,"august":8,"september":9,"oktober":10,"november":11,"dezember":12}
RE_DATUM_TEXT = re.compile(
    r"\b(\d{1,2})\.\s*(" + "|".join(MONAT) + r")\s+(20\d{2})\b", re.I)


def _daten(text: str) -> list:
    """Alle gültigen Kalenderdaten: [(Match, date)]."""
    out = []
    for rx, lesen in (
            (RE_DATUM_DE, lambda m: (m[3], m[2], m[1])),
            (RE_DATUM_KURZ, lambda m: ("20" + m[3], m[2], m[1])),
            (RE_DATUM_ISO, lambda m: (m[1], m[2], m[3])),
            (RE_DATUM_TEXT, lambda m: (m[3], MONAT[m[2].lower()], m[1]))):
        for m in rx.finditer(text):
            try:
                out.append((m, date(*map(int, lesen(m)))))
            except ValueError:
                continue
    return out


def _quelle_datum(text: str, fallback: date) -> date:
    """Erstes Datum im Text als Dokumentdatum (heuristisch), sonst fallback."""
    return min(_daten(text), key=lambda t: t[0].start(), default=(None, fallback))[1]


def _frist_ende(start: date, zahl: int, einheit: str) -> date:
    """Fristende nach §§ 187 Abs. 1, 188 BGB.

    § 193 BGB (Wochenende/Feiertag) verschiebt bewusst nicht: gilt nicht für
    jede Frist und hängt vom Ort ab – das frühere Datum ist das sichere.
    """
    if einheit in ("tag", "woche"):
        return start + timedelta(days=zahl * (7 if einheit == "woche" else 1))
    monate = start.year * 12 + start.month - 1 + zahl * (12 if einheit == "jahr" else 1)
    jahr, monat = monate // 12, monate % 12 + 1
    return date(jahr, monat, min(start.day, monthrange(jahr, monat)[1]))


def extrahieren(text: str, quell_datum: date | None = None,
                nur_benannte: bool = False) -> list:
    """Liefert [{datum, text}] – erkannte Fristen aus einem Dokumenttext.

    nur_benannte (XML): Nur Angaben direkt nach dem Wort „Frist“. Sonst würden
    Rechnungs- und Fälligkeitsdaten einer E-Rechnung zu Fristen.
    """
    if quell_datum is None:
        quell_datum = date.today()
    out, gesehene = [], set()
    basis = _quelle_datum(text[:2000], quell_datum)

    def _add(d: date, kontext: str):
        if d in gesehene:
            return
        # shortcut: Fristen, die deutlich in der Vergangenheit liegen (>90 T.), ignorieren –
        # dokumenthistorische Daten sind keine Wiedervorlagen
        if (d - quell_datum).days < -90:
            return
        gesehene.add(d)
        out.append({"datum": d.isoformat(), "text": kontext.strip()[:300]})

    def _benannt(m) -> bool:
        return not nur_benannte or "frist" in m[0].lower()

    for m, d in _daten(text):
        if not _benannt(m):
            continue
        _add(d, text[max(0, m.start() - 60):m.end() + 40].replace("\n", " "))
    RE_ZUGANG = re.compile(r"(?:Zugang|Datum|Erhalt|bekannt)[:\s]*(\d{1,2})\.(\d{1,2})\.((?:20)?\d{2})\b", re.I)
    for m in RE_RELATIV.finditer(text):
        zahl = _ZAHLWORT.get(m.group(1).lower()) or int(m.group(1))
        if not zahl or not _benannt(m):
            continue
        # Basis: Datum nach "ab Zugang:" im Umfeld, sonst Dokumentdatum
        umfeld = text[m.end():m.end()+40]
        zm = RE_ZUGANG.search(umfeld)
        if zm:
            try:
                b = date(2000 + int(zm.group(3)) % 100, int(zm.group(2)), int(zm.group(1)))
            except ValueError:
                b = basis
        else:
            b = basis
        _add(_frist_ende(b, zahl, m.group(2).lower()),
             text[max(0, m.start() - 60):m.end() + 60].replace("\n", " ").strip()
             + f" [berechnet ab {b:%d.%m.%Y} – Zustellung prüfen]")
    return out


def auto_eintragen(mandate_dir, slug: str, db_mod) -> int:
    """Alle Dokument-Volltexte des Mandats scannen, neue Fristen in die DB.
    Rückgabe: Anzahl neuer Fristen."""
    dok = mandate_dir / "dokumente"
    if not dok.exists():
        return 0
    originale = list((mandate_dir / "eingang").glob("*"))
    # Nur eindeutige Namen: In alten Fällen könnte der Text zu einem PDF gehören
    xml = {f.stem for f in originale if f.suffix.lower() == ".xml"} - {
        f.stem for f in originale if f.suffix.lower() != ".xml"}
    neu = 0
    for txt in sorted(dok.glob("*.txt")) + sorted(dok.glob("*.csv")):
        try:
            text = txt.read_text(encoding="utf-8", errors="replace")
            # Dateidatum statt heute: sonst wandern Fristen bei jedem Scan
            stand = date.fromtimestamp(txt.stat().st_mtime)
        except Exception:  # noqa: BLE001
            continue
        for f in extrahieren(text, stand, txt.stem in xml):
            r = db_mod.add_frist(slug, f["datum"], "auto: " + f["text"][:450])
            if not r.get("duplikat"):
                neu += 1
    return neu
