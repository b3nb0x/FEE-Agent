"""FEE-Agent kalender – Fristen und Termine als iCalendar (RFC 5545)."""
import time


def _text(s: str) -> str:
    for zeichen in "\\;,":  # Backslash zuerst
        s = s.replace(zeichen, "\\" + zeichen)
    return " ".join(s.split())  # keine Zeilenumbrüche: sonst eigene ICS-Zeilen möglich


def _falten(zeile: str) -> str:
    """Zeilen auf höchstens 75 Bytes umbrechen, ohne Umlaute zu zerteilen."""
    teile, akt = [], ""
    for z in zeile:
        if len((akt + z).encode()) > 74:
            teile.append(akt)
            akt = ""
        akt += z
    return "\r\n ".join(teile + [akt])


def ics(fristen: list, termine: list) -> str:
    """Fristtexte bleiben bewusst draußen: Kalender landen oft in der Cloud."""
    stempel = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    zeilen = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//FEE-Agent//DE"]

    def eintrag(uid, start, titel, beschreibung=""):
        zeilen.extend(["BEGIN:VEVENT", f"UID:{uid}@fee-agent", f"DTSTAMP:{stempel}", start,
                       f"SUMMARY:{_text(titel)}",
                       *([f"DESCRIPTION:{_text(beschreibung)}"] if beschreibung else []),
                       "END:VEVENT"])

    for f in fristen:
        h = f.get("hinweis_193")
        eintrag(f"frist-{f['id']}", "DTSTART;VALUE=DATE:" + f["datum"].replace("-", ""),
                f"Frist: {f['mandate']}",
                # nur das Datum, kein Fristtext
                h and f"Nach § 193 BGB ggf. {h['datum'][8:]}.{h['datum'][5:7]}.{h['datum'][:4]} – prüfen")
    for t in termine:
        tag, zeit = t["datum"].replace("-", ""), t["uhrzeit"].replace(":", "")
        eintrag(f"termin-{t['id']}",
                f"DTSTART:{tag}T{zeit.zfill(4)}00" if zeit else f"DTSTART;VALUE=DATE:{tag}",
                t["titel"])
    return "\r\n".join(map(_falten, zeilen + ["END:VCALENDAR"])) + "\r\n"
