"""Gesetzliche Feiertage je Bundesland, ohne Fremdpakete.

Nur Feiertage, die im ganzen Land gelten. Was nur in einzelnen Gemeinden gilt
(z. B. Mariä Himmelfahrt in Bayern), steht in HINWEISE und wird nicht gerechnet:
FEE-Agent kennt den Gerichts- oder Wohnort nicht.
"""
from datetime import date, timedelta

LAENDER = {"BW": "Baden-Württemberg", "BY": "Bayern", "BE": "Berlin", "BB": "Brandenburg",
           "HB": "Bremen", "HH": "Hamburg", "HE": "Hessen", "MV": "Mecklenburg-Vorpommern",
           "NI": "Niedersachsen", "NW": "Nordrhein-Westfalen", "RP": "Rheinland-Pfalz",
           "SL": "Saarland", "SN": "Sachsen", "ST": "Sachsen-Anhalt",
           "SH": "Schleswig-Holstein", "TH": "Thüringen"}

HINWEISE = {
    "BY": "Mariä Himmelfahrt (15.08.) ist nur in Gemeinden mit überwiegend katholischer "
          "Bevölkerung Feiertag, das Augsburger Friedensfest (08.08.) nur in Augsburg. "
          "Beides rechnet FEE-Agent nicht: am Ort prüfen.",
    "SN": "Fronleichnam ist nur in einzelnen Gemeinden (Landkreise Bautzen, Görlitz) Feiertag. "
          "FEE-Agent rechnet ihn nicht: am Ort prüfen.",
    "TH": "Fronleichnam ist nur in einzelnen Gemeinden (Eichsfeld, Wartburgkreis) Feiertag. "
          "FEE-Agent rechnet ihn nicht: am Ort prüfen.",
}


def ostersonntag(jahr: int) -> date:
    """Gregorianischer Ostersonntag (Anonymer Gregorianischer Algorithmus)."""
    a, b, c = jahr % 19, jahr // 100, jahr % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7  # noqa: E741 – Bezeichnung aus dem Algorithmus
    m = (a + 11 * h + 19 * l) // 433
    monat = (h + l - 7 * m + 90) // 25
    return date(jahr, monat, (h + l - 7 * m + 33 * monat + 19) % 32)


def feiertage(jahr: int, land: str = "") -> dict:
    """{date: Name}. Ohne Land nur die bundeseinheitlichen Feiertage."""
    o = ostersonntag(jahr)
    t = {date(jahr, 1, 1): "Neujahr", o - timedelta(2): "Karfreitag",
         o + timedelta(1): "Ostermontag", date(jahr, 5, 1): "Tag der Arbeit",
         o + timedelta(39): "Christi Himmelfahrt", o + timedelta(50): "Pfingstmontag",
         date(jahr, 10, 3): "Tag der Deutschen Einheit", date(jahr, 12, 25): "1. Weihnachtstag",
         date(jahr, 12, 26): "2. Weihnachtstag"}
    if jahr == 2017:
        t[date(2017, 10, 31)] = "Reformationstag (500 Jahre)"
    reformation = {"BB", "MV", "SN", "ST", "TH"} | ({"HB", "HH", "NI", "SH"} if jahr >= 2018 else set())
    regeln = [
        ({"BW", "BY", "ST"}, date(jahr, 1, 6), "Heilige Drei Könige"),
        ({"BE"} if jahr >= 2019 else set(), date(jahr, 3, 8), "Internationaler Frauentag"),
        ({"MV"} if jahr >= 2023 else set(), date(jahr, 3, 8), "Internationaler Frauentag"),
        ({"BE"} if jahr in (2020, 2025) else set(), date(jahr, 5, 8), "Tag der Befreiung"),
        ({"BB"}, o, "Ostersonntag"),
        ({"BB"}, o + timedelta(49), "Pfingstsonntag"),
        ({"BW", "BY", "HE", "NW", "RP", "SL"}, o + timedelta(60), "Fronleichnam"),
        ({"SL"}, date(jahr, 8, 15), "Mariä Himmelfahrt"),
        ({"TH"} if jahr >= 2019 else set(), date(jahr, 9, 20), "Weltkindertag"),
        (reformation, date(jahr, 10, 31), "Reformationstag"),
        ({"BW", "BY", "NW", "RP", "SL"}, date(jahr, 11, 1), "Allerheiligen"),
        # Mittwoch vor dem 23. November
        ({"SN"}, date(jahr, 11, 22) - timedelta((date(jahr, 11, 22).weekday() - 2) % 7),
         "Buß- und Bettag"),
    ]
    t.update({tag: name for laender, tag, name in regeln if land in laender})
    return t
