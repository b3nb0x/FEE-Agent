"""FEE-Agent xrechnung – XML-ENTWURF einer Rechnung (keine gültige E-Rechnung).

shortcut: Pflichtangaben nach EN 16931 (Anschrift, Steuernummer/USt-IdNr.,
Steuersatz, Zahlungsziel) erfasst FEE-Agent nicht. Für eine echte E-Rechnung
diese Daten ergänzen und das Ergebnis mit einem EN-16931-Validator prüfen.
"""
from xml.sax.saxutils import escape


def entwurf(rechnung: dict, verkaeufer: str, kaeufer: str) -> str:
    satz = rechnung["stundensatz"]
    positionen = "\n".join(
        f'<Position nr="{i}"><Datum>{escape(p["datum"])}</Datum>'
        f'<Leistung>{escape(p["text"])}</Leistung>'
        f'<Minuten>{p["minuten"]}</Minuten>'
        f'<Betrag>{p["minuten"] / 60 * satz:.2f}</Betrag></Position>'
        for i, p in enumerate(rechnung["positionen"], start=1))
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!-- ENTWURF: keine gültige XRechnung/ZUGFeRD-Rechnung, nicht versenden -->
<RechnungsEntwurf status="ENTWURF">
<Nummer>{escape(rechnung['nummer'])}</Nummer>
<Datum>{escape(rechnung['datum'])}</Datum>
<Verkaeufer>{escape(verkaeufer)}</Verkaeufer>
<Kaeufer>{escape(kaeufer)}</Kaeufer>
<Stundensatz>{satz:.2f}</Stundensatz>
{positionen}
<Summe waehrung="EUR">{rechnung['betrag']:.2f}</Summe>
</RechnungsEntwurf>"""
