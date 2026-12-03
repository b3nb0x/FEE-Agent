"""FEE-Agent db – SQLite als zentrale Ablage.

Einstellungen, Nutzer/Rollen und Mandats-Memory liegen in einer
Einzeldatenbank unter ~/.config/fee-agent/feeagent.db (außerhalb des
Repos → überlebt Updates). Bestehende JSON-/JSONL-Dateien werden beim
ersten Zugriff importiert und als .bak liegen gelassen.

Mandat-Ordner (Dokumente, MANDAT.md, Fristen) bleiben im Dateisystem –
PDFs/Scans gehören nicht in die DB.
"""
import json
import os
import re
import sqlite3
import threading
import time
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

from . import freigabe, schema

DB_PATH = Path(os.environ.get(
    "FEE_DB_PATH", Path.home() / ".config" / "fee-agent" / "feeagent.db"))


_bereit: set = set()  # Datenbanken, deren Schema in diesem Prozess geprüft ist
_schema_lock = threading.Lock()


def conn() -> sqlite3.Connection:
    pfad = DB_PATH  # einmal lesen: wechselt DB_PATH dazwischen, gälte sonst die falsche Datei als angelegt
    pfad.parent.mkdir(parents=True, exist_ok=True)
    pfad.touch(mode=0o600)
    if pfad.stat().st_mode & 0o077:  # Mandatsdaten + API-Key: nur Besitzer
        pfad.chmod(0o600)
    c = sqlite3.connect(pfad)
    with _schema_lock:
        if pfad not in _bereit:
            schema.anlegen(c)
            _bereit.add(pfad)
    return c


def lesbar() -> bool:
    """Nur lesen, ohne etwas anzulegen. In WAL stören Schreibende und Sicherungen nicht."""
    try:
        with closing(sqlite3.connect(f"file:{quote(str(DB_PATH))}?mode=ro", uri=True,
                                     timeout=2)) as c:
            c.execute("SELECT 1 FROM settings LIMIT 1").fetchone()
        return True
    except sqlite3.Error:
        return False


def init() -> None:
    """Beim Start: Schema anlegen und alte JSON-Dateien einmalig übernehmen."""
    conn().close()
    _import_json_file(DB_PATH.parent / "config.json", "settings", ("key", "value"))
    _import_json_file(DB_PATH.parent / "users.json", "users", ("name", "role"))


def _import_json_file(pfad: Path, tabelle: str, spalten: tuple) -> None:
    """Einmalige Migration einer JSON-Datei in die DB (danach .bak)."""
    if not pfad.exists():
        return
    daten = json.loads(pfad.read_text(encoding="utf-8"))
    with conn() as c:
        have = c.execute(f"SELECT COUNT(*) FROM {tabelle}").fetchone()[0]
        if have == 0:
            if tabelle == "users":
                c.executemany("INSERT INTO users VALUES(?,?)",
                              [(k, v["role"]) for k, v in daten.items()])
            elif tabelle == "settings":
                c.executemany("INSERT INTO settings VALUES(?,?)", daten.items())
    pfad.rename(pfad.with_suffix(pfad.suffix + ".bak"))


# ------------------------------------------------------------------ Settings

def get_settings(defaults: dict) -> dict:
    with conn() as c:
        return {**defaults, **dict(c.execute("SELECT key, value FROM settings"))}


def set_settings(cfg: dict) -> None:
    with conn() as c:
        c.executemany("INSERT INTO settings(key,value) VALUES(?,?) "
                      "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      cfg.items())


# ------------------------------------------------------------------ Nutzer

# Alle Änderungen in einer Transaktion: Auch der Befehl feeagent.konto schreibt, in einem
# eigenen Prozess. users nie leeren und neu schreiben, das löscht alle Passwörter (Trigger).

class LetzterAdmin(Exception):
    """Ohne diesen Nutzer gäbe es keinen Admin mehr."""


def load_users() -> dict:
    """Für die Verwaltung: Rolle und Art des Passworts, nie der Hash."""
    with conn() as c:
        return {name: {"role": role, "passwort": passwort} for name, role, passwort in c.execute(
            "SELECT name, role, CASE start WHEN 1 THEN 'start' WHEN 0 THEN 'eigen' ELSE 'fehlt' "
            "END FROM users LEFT JOIN passwoerter USING(name) ORDER BY name")}


def konto(name: str) -> dict | None:
    """hash und start sind None, wenn es noch kein Passwort gibt."""
    with conn() as c:
        row = c.execute("SELECT role, hash, start FROM users LEFT JOIN passwoerter USING(name) "
                        "WHERE name=?", (name,)).fetchone()
    return dict(zip(("role", "hash", "start"), row)) if row else None


def _passwort_setzen(c, name: str, hash_: str, start: bool) -> None:
    c.execute("INSERT OR REPLACE INTO passwoerter VALUES(?,?,?)", (name, hash_, int(start)))


def nutzer_neu(name: str, role: str, hash_: str) -> bool:
    """Nutzer mit Startpasswort anlegen. False = den Namen gibt es schon."""
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        neu = c.execute("INSERT OR IGNORE INTO users VALUES(?,?)", (name, role)).rowcount > 0
        if neu:
            _passwort_setzen(c, name, hash_, True)
    return neu


def admin_setzen(name: str, hash_: str) -> bool:
    """Admin anlegen oder sein Passwort ersetzen. False = der Nutzer ist kein Admin."""
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("INSERT OR IGNORE INTO users VALUES(?,'admin')", (name,))
        if c.execute("SELECT role FROM users WHERE name=?", (name,)).fetchone() != ("admin",):
            return False
        _passwort_setzen(c, name, hash_, False)
    return True


def startpasswort_setzen(name: str, hash_: str) -> bool:
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        if not c.execute("SELECT 1 FROM users WHERE name=?", (name,)).fetchone():
            return False
        _passwort_setzen(c, name, hash_, True)
    return True


def passwort_aendern(name: str, alt: str, neu: str) -> bool:
    """False = der alte Hash gilt nicht mehr (inzwischen geändert, zurückgesetzt, entfernt)."""
    with conn() as c:
        return c.execute("UPDATE passwoerter SET hash=?, start=0 WHERE name=? AND hash=?",
                         (neu, name, alt)).rowcount > 0


def _letzter_admin(c, name: str) -> bool:
    """Admins ohne Passwort (nach dem Update) zählen nicht: Sie können sich nicht anmelden."""
    return c.execute("SELECT 1 FROM users WHERE name=? AND role='admin' AND NOT EXISTS("
                     "SELECT 1 FROM users u JOIN passwoerter p ON p.name=u.name "
                     "WHERE u.role='admin' AND u.name<>?)", (name, name)).fetchone() is not None


def nutzer_rolle(name: str, role: str) -> bool:
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        if role != "admin" and _letzter_admin(c, name):
            raise LetzterAdmin
        return c.execute("UPDATE users SET role=? WHERE name=?", (role, name)).rowcount > 0


def nutzer_entfernen(name: str) -> bool:
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        if _letzter_admin(c, name):
            raise LetzterAdmin
        return c.execute("DELETE FROM users WHERE name=?", (name,)).rowcount > 0


# ------------------------------------------------------------------ Memory

def _mandat_key(mandate_dir: Path) -> str:
    return mandate_dir.name


def add(mandate_dir: Path, typ: str, inhalt: str, quelle: str = "master") -> dict:
    eintrag = {"t": round(time.time(), 2), "typ": typ,
               "inhalt": inhalt.strip()[:100_000], "quelle": quelle}
    with conn() as c:
        cur = c.execute(
            "INSERT INTO memory(mandate,t,typ,inhalt,quelle) VALUES(?,?,?,?,?)",
            (_mandat_key(mandate_dir), eintrag["t"], typ, eintrag["inhalt"], quelle))
        eintrag["id"] = cur.lastrowid
    return eintrag


def all_entries(mandate_dir: Path) -> list:
    _import_memory_jsonl(mandate_dir)
    with conn() as c:
        return [dict(zip(("id", "t", "typ", "inhalt", "quelle"), row)) for row in
                c.execute("SELECT id,t,typ,inhalt,quelle FROM memory WHERE mandate=? "
                          "ORDER BY id", (_mandat_key(mandate_dir),))]


def _import_memory_jsonl(mandate_dir: Path) -> None:
    """Alte memory.jsonl des Mandats einmalig in die DB übernehmen."""
    p = mandate_dir / "memory.jsonl"
    if not p.exists():
        return
    key = _mandat_key(mandate_dir)
    with conn() as c:
        for zeile in p.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(zeile)
                c.execute("INSERT INTO memory(mandate,t,typ,inhalt,quelle) "
                          "VALUES(?,?,?,?,?)",
                          (key, e.get("t", 0), e.get("typ", "fakt"),
                           e.get("inhalt", ""), e.get("quelle", "import")))
            except json.JSONDecodeError:
                continue
    p.rename(p.with_suffix(".jsonl.bak"))


def search(mandate_dir: Path, begriff: str, limit: int = 20) -> list:
    hits = [e for e in all_entries(mandate_dir)
            if begriff.lower() in e["inhalt"].lower()]
    return hits[-limit:]


def add_frist(mandate: str, datum: str, text: str) -> dict:
    with conn() as c:
        # Duplikatschutz. Nur automatisch erkannte Fristen am Textanfang vergleichen: Derselbe
        # Auszug kommt mit anderem Umfeld wieder. Eine eigene Frist darf nie still wegfallen.
        auto = text.startswith("auto:")
        alt = c.execute("SELECT id,datum,text,erledigt FROM fristen WHERE mandate=? AND ((datum=? AND "
                        + ("substr(text,1,60)=substr(?,1,60)" if auto else "text=?") + ") OR auto_key=?)",
                        (mandate, datum, text, f"{datum}|{text[:60]}" if auto else None)).fetchone()
        if alt:
            return {"id": alt[0], "mandate": mandate, "datum": alt[1],
                    "text": alt[2], "erledigt": alt[3], "duplikat": True}
        cur = c.execute("INSERT INTO fristen(mandate,datum,text,erledigt) "
                        "VALUES(?,?,?,0)", (mandate, datum, text))
    return {"id": cur.lastrowid, "mandate": mandate, "datum": datum,
            "text": text, "erledigt": 0}


def fristen(mandate: str) -> list:
    with conn() as c:
        rows = c.execute("SELECT id,datum,text,erledigt FROM fristen "
                         "WHERE mandate=? ORDER BY datum", (mandate,)).fetchall()
    heute = time.strftime("%Y-%m-%d")
    return [{"id": r[0], "mandate": mandate, "datum": r[1], "text": r[2],
             "erledigt": r[3], "ueberfaellig": r[1] < heute} for r in rows]


def frist_erledigt(fid: int, mandate: str, erledigt: bool = True) -> bool:
    with conn() as c:
        return c.execute("UPDATE fristen SET erledigt=? WHERE id=? AND mandate=?",
                         (int(erledigt), fid, mandate)).rowcount > 0


def _vorfrist(datum: str, text: str, tage: int) -> tuple:
    return ((date.fromisoformat(datum) - timedelta(days=tage)).isoformat(),
            f"⏰ Vorfrist ({tage} T. vor): {text}")


def frist_aendern(fid: int, mandate: str, datum: str, text: str) -> dict | None:
    """Frist samt zugehöriger Vorfrist ändern. Rückgabe: alter Stand."""
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        alt = c.execute("SELECT datum, text FROM fristen WHERE id=? AND mandate=?",
                        (fid, mandate)).fetchone()
        if not alt:
            return None
        key = f"{alt[0]}|{alt[1][:60]}" if alt[1].startswith("auto:") else None
        c.execute("UPDATE fristen SET datum=?, text=?, auto_key=COALESCE(auto_key, ?) "
                  "WHERE id=?", (datum, text, key, fid))
        for vid, vdatum, vtext in c.execute(
                "SELECT id, datum, text FROM fristen WHERE mandate=? AND text LIKE ?",
                (mandate, "⏰ Vorfrist (%")).fetchall():
            m = re.match(r"⏰ Vorfrist \((\d+) T\. vor\): ", vtext)
            if m and (vdatum, vtext) == _vorfrist(*alt, int(m[1])):
                c.execute("UPDATE fristen SET datum=?, text=? WHERE id=?",
                          (*_vorfrist(datum, text, int(m[1])), vid))
    return {"datum": alt[0], "text": alt[1]}


def kontakte(mandate: str) -> list:
    """Kontakte eines Mandats (Mandant, Gegner, Gericht, Zeugen)."""
    with conn() as c:
        return [dict(zip(("id", "mandate", "rolle", "name", "kontakt"), row))
                for row in c.execute(
                    "SELECT id,mandate,rolle,name,kontakt FROM kontakte "
                    "WHERE mandate=? ORDER BY rolle, name", (mandate,))]


def kontakt_add(mandate: str, rolle: str, name: str, kontakt: str) -> dict:
    with conn() as c:
        cur = c.execute("INSERT INTO kontakte(mandate,rolle,name,kontakt) "
                        "VALUES(?,?,?,?)", (mandate, rolle, name, kontakt))
    return {"id": cur.lastrowid, "mandate": mandate, "rolle": rolle,
            "name": name, "kontakt": kontakt}


def kontakt_del(kid: int, mandate: str) -> None:
    with conn() as c:
        c.execute("DELETE FROM kontakte WHERE id=? AND mandate=?",
                  (kid, mandate))


def delete_note(mandate_dir: Path, note_id: int) -> None:
    """Handnotiz entfernen (nur eigene Handnotizen, keine Workflow-Einträge)."""
    with conn() as c:
        c.execute("DELETE FROM memory WHERE id=? AND mandate=? AND quelle='handnotiz'",
                  (note_id, _mandat_key(mandate_dir)))


# ------------------------------------------------------------------ Zeiten

def zeiten(mandate: str) -> list:
    with conn() as c:
        rows = c.execute("SELECT id,datum,minuten,text,abgerechnet FROM zeiten "
                         "WHERE mandate=? ORDER BY datum, id", (mandate,)).fetchall()
    return [{"id": r[0], "mandate": mandate, "datum": r[1], "minuten": r[2],
             "text": r[3], "abgerechnet": r[4]} for r in rows]


def zeit_add(mandate: str, datum: str, minuten: int, text: str) -> dict:
    with conn() as c:
        cur = c.execute("INSERT INTO zeiten(mandate,datum,minuten,text,abgerechnet) "
                        "VALUES(?,?,?,?,0)", (mandate, datum, minuten, text))
    return {"id": cur.lastrowid, "mandate": mandate, "datum": datum,
            "minuten": minuten, "text": text, "abgerechnet": 0}


def zeit_del(zid: int, mandate: str) -> None:
    with conn() as c:
        c.execute("DELETE FROM zeiten WHERE id=? AND mandate=? AND abgerechnet=0",
                  (zid, mandate))


def zeiten_summe(mandate: str) -> dict:
    """Offene und abgerechnete Minuten des Mandats."""
    with conn() as c:
        offen = c.execute("SELECT COALESCE(SUM(minuten),0) FROM zeiten "
                          "WHERE mandate=? AND abgerechnet=0", (mandate,)).fetchone()[0]
        abrech = c.execute("SELECT COALESCE(SUM(minuten),0) FROM zeiten "
                           "WHERE mandate=? AND abgerechnet=1", (mandate,)).fetchone()[0]
    return {"offen_min": offen, "abgerechnet_min": abrech}


def zeiten_abrechnen(mandate: str) -> int:
    """Alle offenen Zeiten als abgerechnet markieren. Rückgabe: Anzahl."""
    with conn() as c:
        cur = c.execute("UPDATE zeiten SET abgerechnet=1 "
                        "WHERE mandate=? AND abgerechnet=0", (mandate,))
    return cur.rowcount


# ------------------------------------------------------------------ Rechnungen

def kanzlei() -> dict:
    return json.loads(get_settings({}).get("kanzlei", "{}"))


def kanzlei_set(daten: dict) -> None:
    set_settings({"kanzlei": json.dumps(daten, ensure_ascii=False)})


def empfaenger(mandate: str) -> dict:
    with conn() as c:
        row = c.execute("SELECT daten FROM empfaenger WHERE mandate=?", (mandate,)).fetchone()
    return json.loads(row[0]) if row else {}


def empfaenger_set(mandate: str, daten: dict) -> None:
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO empfaenger VALUES(?,?)",
                  (mandate, json.dumps(daten, ensure_ascii=False)))


def _neue_nummer(c) -> str:
    """Rechnungsnummern müssen kanzleiweit eindeutig sein, nicht je Mandat (ein Nummernkreis)."""
    n = c.execute("SELECT COUNT(*) FROM rechnungen").fetchone()[0] + 1
    while c.execute("SELECT 1 FROM rechnungen WHERE nummer=?", (
            nummer := f"R{time.strftime('%Y%m%d')}-{n}",)).fetchone():
        n += 1
    return nummer


def _vorschuesse(c, mandate: str, ids: list) -> list:
    """Bezahlte, nicht stornierte, noch nicht angerechnete Vorschussrechnungen des Falls."""
    out = []
    for vid in dict.fromkeys(ids):
        row = c.execute(
            "SELECT nummer, datum, daten, art, zahlstatus,"
            " EXISTS(SELECT 1 FROM rechnungen s WHERE s.storno_von=r.id),"
            " EXISTS(SELECT 1 FROM anrechnungen a WHERE a.vorschuss_id=r.id)"
            " FROM rechnungen r WHERE id=? AND mandate=?", (vid, mandate)).fetchone()
        if not row or row[3] != "vorschuss" or not row[2]:
            raise ValueError("Vorschussrechnung nicht gefunden")
        if row[4] != "bezahlt" or row[5] or row[6]:
            raise ValueError(f"Vorschussrechnung {row[0]} ist nicht bezahlt, storniert "
                             "oder schon angerechnet")
        d = json.loads(row[2])
        out.append({"id": vid, "nummer": row[0], "datum": row[1], "netto": d["netto"],
                    "ust": d["ust"], "brutto": d["brutto"]})
    return out


def rechnung_erstellen(mandate: str, stundensatz: float, kanzlei: dict, empfaenger: dict,
                       art: str = "rechnung", mit_zeiten: bool = True, extra: list = (),
                       pauschale: bool = False, vorschuss_ids: list = ()) -> dict | None:
    """Rechnung aus abgerechneten, noch nicht fakturierten Zeiten und weiteren Positionen.
    Alle Angaben werden mitgespeichert: spätere Stammdaten ändern alte Rechnungen nicht.
    None = keine Positionen. ValueError = Eingabe passt nicht (Text für den Nutzer)."""
    from . import xrechnung
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")  # keine Doppelabrechnung bei Parallelaufruf
        rows = c.execute("SELECT id, minuten, text, datum FROM zeiten "
                         "WHERE mandate=? AND abgerechnet=1 AND rechnung_id IS NULL "
                         "ORDER BY datum, id",
                         (mandate,)).fetchall() if mit_zeiten else []
        if not rows and not extra:
            return None
        if rows and stundensatz <= 0:
            raise ValueError("Erst einen Stundensatz eingeben oder in den Einstellungen festlegen")
        vorschuesse = _vorschuesse(c, mandate, vorschuss_ids)
        daten = xrechnung.berechnen(
            kanzlei, empfaenger,
            [{"datum": r[3], "minuten": r[1], "text": r[2]} for r in rows],
            stundensatz, date.today(), extra, pauschale,
            [{k: v[k] for k in ("nummer", "datum", "netto", "ust", "brutto")} for v in vorschuesse],
            art)
        cur = c.execute("INSERT INTO rechnungen(mandate,nummer,datum,stundensatz,"
                        "summe_min,betrag,daten,art) VALUES(?,?,?,?,?,?,?,?)",
                        (mandate, _neue_nummer(c), time.strftime("%Y-%m-%d"),
                         stundensatz if rows else 0, sum(r[1] for r in rows), daten["netto"],
                         json.dumps(daten, ensure_ascii=False), art))
        rid = cur.lastrowid
        c.executemany("UPDATE zeiten SET rechnung_id=? WHERE id=?",
                      [(rid, r[0]) for r in rows])
        c.executemany("INSERT INTO anrechnungen(vorschuss_id,schluss_id,mandate) VALUES(?,?,?)",
                      [(v["id"], rid, mandate) for v in vorschuesse])
    return rechnung(rid, mandate)


def rechnung_stornieren(rid: int, mandate: str) -> dict:
    """Stornorechnung mit neuer Nummer, gleichen Positionen und Beträgen. Das Original bleibt
    unverändert (Verweis steht im Storno), seine Zeiten werden wieder frei, angerechnete
    Vorschüsse ebenfalls. ValueError = nicht erlaubt (Text für den Nutzer)."""
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute(
            "SELECT nummer, datum, stundensatz, summe_min, betrag, daten, COALESCE(art,'rechnung'),"
            " EXISTS(SELECT 1 FROM rechnungen s WHERE s.storno_von=r.id),"
            " (SELECT b.nummer FROM anrechnungen a JOIN rechnungen b ON b.id=a.schluss_id"
            "  WHERE a.vorschuss_id=r.id)"
            " FROM rechnungen r WHERE id=? AND mandate=?", (rid, mandate)).fetchone()
        if not row:
            raise LookupError("Rechnung nicht gefunden")
        nummer, datum_, satz, minuten, betrag, daten, art, storniert, schluss = row
        if not daten:
            raise ValueError("Alte Rechnung ohne Pflichtangaben: kein Storno möglich")
        if art == "storno":
            raise ValueError("Eine Stornorechnung lässt sich nicht stornieren")
        if storniert:
            raise ValueError(f"Rechnung {nummer} ist schon storniert")
        if schluss:
            raise ValueError(f"Vorschuss ist in der Schlussrechnung {schluss} angerechnet: "
                             "erst die Schlussrechnung stornieren")
        d = {**json.loads(daten), "art": "storno", "storno": {"nummer": nummer, "datum": datum_}}
        cur = c.execute("INSERT INTO rechnungen(mandate,nummer,datum,stundensatz,summe_min,"
                        "betrag,daten,art,storno_von) VALUES(?,?,?,?,?,?,?,?,?)",
                        (mandate, _neue_nummer(c), time.strftime("%Y-%m-%d"), satz, minuten,
                         betrag, json.dumps(d, ensure_ascii=False), "storno", rid))
        c.execute("UPDATE zeiten SET rechnung_id=NULL WHERE rechnung_id=? AND mandate=?",
                  (rid, mandate))
        c.execute("DELETE FROM anrechnungen WHERE schluss_id=?", (rid,))
    return rechnung(cur.lastrowid, mandate)


def rechnung_kosit(rid: int, ergebnis: dict) -> None:
    """Nur das erste Ergebnis bleibt, ein Auslöser verhindert spätere Änderungen."""
    with conn() as c:
        c.execute("UPDATE rechnungen SET kosit=? WHERE id=? AND kosit IS NULL",
                  (json.dumps(ergebnis, ensure_ascii=False), rid))


# Art, Storno-Verknüpfung (beide Richtungen) und Anrechnung jeder Rechnung
_SPALTEN = ("SELECT id,mandate,nummer,datum,stundensatz,summe_min,betrag,zahlstatus,gezahlt_am,"
            "kosit,COALESCE(art,'rechnung'),"
            "(SELECT o.nummer FROM rechnungen o WHERE o.id=r.storno_von),"
            "(SELECT s.nummer FROM rechnungen s WHERE s.storno_von=r.id),"
            "(SELECT b.nummer FROM anrechnungen a JOIN rechnungen b ON b.id=a.schluss_id"
            " WHERE a.vorschuss_id=r.id),daten FROM rechnungen r ")


def _rechnung_kopf(row) -> dict:
    return {**dict(zip(("id", "mandate", "nummer", "datum", "stundensatz", "summe_min", "betrag"),
                       row[:7])),
            "zahlstatus": row[7] or "offen", "gezahlt_am": row[8] or "",
            "kosit": json.loads(row[9]) if row[9] else None, "art": row[10],
            "storno_zu": row[11], "storniert_durch": row[12], "angerechnet_in": row[13]}


def rechnungen(mandate: str) -> list:
    with conn() as c:
        return [{**_rechnung_kopf(row),
                 "brutto": json.loads(row[14])["brutto"] if row[14] else row[6]}
                for row in c.execute(_SPALTEN + "WHERE mandate=? ORDER BY id DESC", (mandate,))]


def rechnung(rid: int, mandate: str) -> dict | None:
    """Rechnung mit Positionen (die zugehörigen Zeiten)."""
    with conn() as c:
        row = c.execute(_SPALTEN + "WHERE id=? AND mandate=?", (rid, mandate)).fetchone()
        if not row:
            return None
        pos = c.execute("SELECT datum,minuten,text FROM zeiten "
                        "WHERE rechnung_id=? ORDER BY datum", (rid,)).fetchall()
    return {**_rechnung_kopf(row), "daten": json.loads(row[14]) if row[14] else None,
            "positionen": [{"datum": p[0], "minuten": p[1], "text": p[2]} for p in pos]}


def kanzleirechnung_pruefung_setzen(datei: str, ergebnis: dict) -> None:
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO kanzleirechnung_pruefungen VALUES(?,?)",
                  (datei, json.dumps(ergebnis, ensure_ascii=False)))


def kanzleirechnung_pruefungen() -> dict:
    """Dateiname → letztes KoSIT-Ergebnis."""
    with conn() as c:
        return {d: json.loads(e) for d, e in
                c.execute("SELECT datei, ergebnis FROM kanzleirechnung_pruefungen")}


# ------------------------------------------------------------------ Vorlagen

def vorlagen() -> list:
    """Kanzleiweite Schriftsatz-Vorlagen (Name → Text)."""
    with conn() as c:
        return [{"name": r[0], "text": r[1]} for r in
                c.execute("SELECT name, text FROM vorlagen ORDER BY name")]


def vorlage_speichern(name: str, text: str) -> None:
    with conn() as c:
        c.execute("INSERT INTO vorlagen(name,text) VALUES(?,?) "
                  "ON CONFLICT(name) DO UPDATE SET text=excluded.text",
                  (name, text))


def vorlage_weg(name: str) -> None:
    with conn() as c:
        c.execute("DELETE FROM vorlagen WHERE name=?", (name,))


# ------------------------------------------------------------------ Portal

PORTAL_TAGE = 30


def portal_token(mandate: str) -> tuple:
    """Gültigen Portal-Token holen oder neu erzeugen: (token, gültig bis)."""
    import secrets
    with conn() as c:
        row = c.execute("SELECT token, bis FROM portal WHERE mandate=? AND bis>?",
                        (mandate, time.time())).fetchone()
        if row:
            return row
        neu = (secrets.token_urlsafe(24), time.time() + PORTAL_TAGE * 86400)
        c.execute("INSERT OR REPLACE INTO portal(mandate,token,bis) VALUES(?,?,?)",
                  (mandate, *neu))
    return neu


def portal_widerrufen(mandate: str) -> None:
    with conn() as c:
        c.execute("DELETE FROM portal WHERE mandate=?", (mandate,))


def portal_mandat(token: str) -> str | None:
    """Mandat zu einem Portal-Token (oder None)."""
    with conn() as c:
        row = c.execute("SELECT mandate FROM portal WHERE token=? AND bis>?",
                        (token, time.time())).fetchone()
    return row[0] if row else None


def alle_fristen() -> list:
    """Wiedervorlage über alle Mandate, sortiert nach Datum."""
    with conn() as c:
        rows = c.execute("SELECT id,mandate,datum,text,erledigt FROM fristen "
                         "ORDER BY datum").fetchall()
    heute = time.strftime("%Y-%m-%d")
    return [{"id": r[0], "mandate": r[1], "datum": r[2], "text": r[3],
             "erledigt": r[4], "ueberfaellig": r[2] < heute} for r in rows]


# ------------------------------------------------------------------ Mandats-Meta

META = ("aktenzeichen", "bemerkung", "anzeigename", "rechtsgebiet", "status")


def alle_meta() -> dict:
    with conn() as c:
        return {r[0]: dict(zip(META, r[1:])) for r in
                c.execute(f"SELECT mandate, {', '.join(META)} FROM mandate_meta")}


def meta(mandate: str) -> dict:
    return alle_meta().get(mandate, dict.fromkeys(META, ""))


def meta_set(mandate: str, **felder) -> None:
    """Nur übergebene Felder ändern (None = unverändert)."""
    with conn() as c:
        c.execute("INSERT OR IGNORE INTO mandate_meta(mandate) VALUES(?)", (mandate,))
        for feld in META:
            if felder.get(feld) is not None:
                c.execute(f"UPDATE mandate_meta SET {feld}=? WHERE mandate=?",
                          (felder[feld], mandate))


# Alle Tabellen mit Falldaten (Protokoll wird gesondert anonymisiert)
FALL_TABELLEN = ("fristen", "kontakte", "zeiten", "rechnungen", "memory", "portal",
                 "termine", "mandate_meta", "empfaenger", "analysen", "ki_freigaben",
                 "unterschrift_codes", "unterschriften", "anrechnungen",
                 "ordner", "datei_ordner",
                 "uebergaben")  # nach mandate_meta: Erst dessen Auslöser sichert die Löschaufträge


def mandat_loeschen(mandate: str, kennung: str) -> None:
    """Alle Einträge eines Mandats endgültig löschen. Im Protokoll bleiben nur
    Zeit, Nutzer und Aktion unter einer neutralen Kennung."""
    c = conn()
    try:
        c.execute("PRAGMA secure_delete=ON")  # gelöschte Inhalte überschreiben
        with c:
            # Ohne diese Zeile liefen die Auslöser nicht
            c.execute("INSERT OR IGNORE INTO mandate_meta(mandate) VALUES(?)", (mandate,))
            for t in FALL_TABELLEN:
                c.execute(f"DELETE FROM {t} WHERE mandate=?", (mandate,))
            c.execute("UPDATE audit SET mandate=?, detail='' WHERE mandate=?",
                      (kennung, mandate))
            # Nur Zeitpunkt und letzte Sicherung, kein Name. Die Nummer gilt auch,
            # wenn die Uhr verstellt war.
            bis = c.execute("SELECT COALESCE(MAX(id), 0) FROM sicherungen").fetchone()[0]
            c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('letzte_loeschung',?)",
                      (json.dumps({"zeit": int(time.time()), "bis_id": bis}),))
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # auch aus der WAL-Datei
    finally:
        c.close()


# ------------------------------------------------------------------ Termine

def termin_add(mandate: str | None, datum: str, uhrzeit: str, titel: str) -> dict:
    with conn() as c:
        cur = c.execute("INSERT INTO termine(mandate,datum,uhrzeit,titel) VALUES(?,?,?,?)",
                        (mandate, datum, uhrzeit, titel))
    return {"id": cur.lastrowid, "mandate": mandate, "datum": datum,
            "uhrzeit": uhrzeit, "titel": titel}


def termine_bis(datum_bis: str, mandate: str | None = None) -> list:
    with conn() as c:
        if mandate:
            rows = c.execute("SELECT id,mandate,datum,uhrzeit,titel FROM termine "
                             "WHERE mandate=? AND datum<=? ORDER BY datum,uhrzeit",
                             (mandate, datum_bis)).fetchall()
        else:
            rows = c.execute("SELECT id,mandate,datum,uhrzeit,titel FROM termine "
                             "WHERE datum<=? ORDER BY datum,uhrzeit",
                             (datum_bis,)).fetchall()
    return [dict(zip(("id","mandate","datum","uhrzeit","titel"), r)) for r in rows]


def termin_del(tid: int) -> None:
    with conn() as c:
        c.execute("DELETE FROM termine WHERE id=?", (tid,))


# ------------------------------------------------------------------ Zahlstatus

def rechnung_zahlstatus(rid: int, mandate: str, status: str, gezahlt_am: str = "") -> None:
    if status not in ("offen", "bezahlt", "mahnung"):
        raise ValueError("status: offen|bezahlt|mahnung")
    with conn() as c:
        c.execute("UPDATE rechnungen SET zahlstatus=?, gezahlt_am=? WHERE id=? AND mandate=?",
                  (status, gezahlt_am, rid, mandate))


# ------------------------------------------------------------------ Kollision

def kollisionspruefung(mandate: str, name: str) -> list:
    """Andere Mandate, in denen die Person Mandant oder Gegner ist (§ 43a BRAO).

    Bewusst großzügig (Teiltreffer in beide Richtungen): ein Hinweis zu viel
    ist harmlos, eine übersehene Kollision nicht.
    """
    gesucht = name.strip().casefold()
    if not gesucht:
        return []
    with conn() as c:
        rows = c.execute("SELECT mandate, name, rolle FROM kontakte "
                         "WHERE rolle IN ('mandant','gegner') AND mandate<>? "
                         "ORDER BY id", (mandate,)).fetchall()
    return [{"mandate": m, "name": n, "rolle": r} for m, n, r in rows
            if gesucht in n.casefold() or n.casefold() in gesucht]


# ------------------------------------------------------------------ Vorfristen

def add_frist_mit_vorfrist(mandate: str, datum: str, text: str,
                           vorfrist_tage: int = 0) -> dict:
    """Frist anlegen + optional Vorfrist (datum - vorfrist_tage) als Erinnerung."""
    r = add_frist(mandate, datum, text)
    if vorfrist_tage > 0 and not r.get("duplikat"):
        add_frist(mandate, *_vorfrist(datum, text, vorfrist_tage))
    return r


# ------------------------------------------------------------------ Audit-Log

def audit(user: str, aktion: str, mandate: str = "", detail: str = "") -> None:
    """Änderung protokollieren (revisionssicher)."""
    with conn() as c:
        _audit(c, user, aktion, mandate, detail)


def _audit(c, user: str, aktion: str, mandate: str = "", detail: str = "") -> None:
    c.execute("INSERT INTO audit(zeit,user,mandate,aktion,detail) VALUES(?,?,?,?,?)",
              (time.strftime("%Y-%m-%d %H:%M:%S"), user[:50], mandate[:100],
               aktion[:100], detail[:500]))


def audit_zuletzt(aktion: str) -> str:
    with conn() as c:
        return c.execute("SELECT MAX(zeit) FROM audit WHERE aktion=?", (aktion,)).fetchone()[0] or ""


def audit_je_fall() -> dict:
    """Fall → Zeit der letzten protokollierten Änderung."""
    with conn() as c:
        return dict(c.execute("SELECT mandate, MAX(zeit) FROM audit WHERE mandate<>'' "
                         "AND aktion NOT LIKE '%-abruf' GROUP BY mandate"))


def audit_liste(mandate: str = "", limit: int = 100) -> list:
    with conn() as c:
        if mandate:
            rows = c.execute("SELECT zeit,user,aktion,detail FROM audit WHERE mandate=? "
                             "ORDER BY id DESC LIMIT ?", (mandate, limit)).fetchall()
        else:
            rows = c.execute("SELECT zeit,user,mandate,aktion,detail FROM audit "
                             "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    keys = ("zeit", "user", "mandate", "aktion", "detail") if not mandate else \
           ("zeit", "user", "aktion", "detail")
    return [dict(zip(keys, r)) for r in rows]


# ------------------------------------------------------------------ Suche

def suche(begriff: str) -> list:
    """Notizen, Fristen, Kontakte, Termine, Aktenzeichen: (mandat, art, text)."""
    gesucht = begriff.casefold()
    with conn() as c:  # in Python vergleichen: SQLite kennt bei Umlauten kein groß/klein
        return [r for r in c.execute("""
            SELECT mandate, 'Frist', datum || ' ' || text FROM fristen
            UNION ALL SELECT mandate, 'Notiz', inhalt FROM memory
            UNION ALL SELECT mandate, 'Kontakt', name || ' ' || kontakt FROM kontakte
            UNION ALL SELECT mandate, 'Termin', datum || ' ' || titel FROM termine
                WHERE mandate IS NOT NULL
            UNION ALL SELECT mandate, 'Aktenzeichen', aktenzeichen || ' ' || bemerkung
                FROM mandate_meta""") if gesucht in (r[2] or "").casefold()]


# ------------------------------------------------------------------ Datenschutzhinweis

_FASSUNG = ("id", "text", "erstellt_von", "erstellt_am", "freigegeben_von",
            "freigegeben_am", "deaktiviert_am")
_FREIGEGEBEN = "freigegeben_am<>'' AND deaktiviert_am=''"


def _fassungen(wo: str, *werte) -> list:
    with conn() as c:
        return [dict(zip(_FASSUNG, r)) for r in c.execute(
            f"SELECT {', '.join(_FASSUNG)} FROM datenschutz_fassungen WHERE {wo} "
            "ORDER BY id DESC", werte)]


def datenschutz_fassungen() -> list:
    return _fassungen("1")


def datenschutz_fassung(fid: int) -> dict | None:
    return next(iter(_fassungen("id=?", fid)), None)


def datenschutz_aktiv() -> dict | None:
    return next(iter(_fassungen(_FREIGEGEBEN)), None)


def datenschutz_neu(text: str, nutzer: str) -> int:
    with conn() as c:
        return c.execute("INSERT INTO datenschutz_fassungen(text,erstellt_von,erstellt_am) "
                         "VALUES(?,?,?)",
                         (text, nutzer, time.strftime("%Y-%m-%d %H:%M:%S"))).lastrowid


def datenschutz_freigeben(fid: int, nutzer: str) -> bool:
    """Fassung freigeben und die bisherige ablösen. False = war schon freigegeben."""
    jetzt = time.strftime("%Y-%m-%d %H:%M:%S")
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        if not c.execute("SELECT 1 FROM datenschutz_fassungen WHERE id=? AND freigegeben_am=''",
                         (fid,)).fetchone():
            return False
        c.execute(f"UPDATE datenschutz_fassungen SET deaktiviert_am=? WHERE {_FREIGEGEBEN}",
                  (jetzt,))
        c.execute("UPDATE datenschutz_fassungen SET freigegeben_von=?, freigegeben_am=? "
                  "WHERE id=?", (nutzer, jetzt, fid))
        # Vergleichsstand: Die Verwaltung warnt, wenn sich Kanzleidaten danach ändern
        # (nur die Felder der Vorlage, keine Bank- und Steuerdaten)
        r = c.execute("SELECT value FROM settings WHERE key='kanzlei'").fetchone()
        stand = json.loads(r[0]) if r else {}
        c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('datenschutz_kanzlei',?)",
                  (json.dumps({f: stand.get(f, "") for f in
                               ("name", "strasse", "plz", "ort", "telefon", "email")}),))
    return True


def datenschutz_zuordnen(mandate: str, fid: int) -> None:
    """Beim Fall merken, welcher Hinweis bei der Online-Anfrage galt."""
    with conn() as c:
        c.execute("UPDATE mandate_meta SET datenschutz_id=? WHERE mandate=?", (fid, mandate))


def datenschutz_deaktivieren() -> None:
    with conn() as c:
        c.execute(f"UPDATE datenschutz_fassungen SET deaktiviert_am=? WHERE {_FREIGEGEBEN}",
                  (time.strftime("%Y-%m-%d %H:%M:%S"),))


# ------------------------------------------------------------------ KI-Analysen

_AKTIV = "status IN ('wartet','laeuft')"
_ANALYSE = ("id", "erstellt", "nutzer", "frage", "modell", "status", "auftrag")


def analyse_neu(mandate: str, nutzer: str, frage: str, art: str = "lokal",
                bestaetigt: int | None = None, auftrag: str = "") -> tuple | None:
    """Ziel und Freigabe prüfen und die Analyse im selben Schritt vormerken.

    bestaetigt ist die Freigabe, deren Ziel der Nutzer beim Start gesehen hat.

    Liefert (ID, festes Ziel) oder None, wenn im Fall schon eine Analyse aktiv ist.
    Löst freigabe.Gesperrt aus, wenn das Ziel nicht genutzt werden darf.
    """
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        if c.execute(f"SELECT 1 FROM analysen WHERE mandate=? AND {_AKTIV}",
                     (mandate,)).fetchone():
            return None
        ziel = _ki_ziele(c)[art]
        fid = _ki_pruefen(c, mandate, ziel)
        if fid is not None and fid != bestaetigt:
            raise freigabe.Gesperrt("Die Cloud-Freigabe wurde inzwischen geändert. Es wurde "
                                    "nichts gesendet. Bitte das Ziel neu bestätigen.")
        aid = c.execute(
            "INSERT INTO analysen(mandate,erstellt,nutzer,frage,modell,status,freigabe_id,auftrag) "
            "VALUES(?,?,?,?,?,'wartet',?,?)",
            (mandate, time.strftime("%Y-%m-%d %H:%M"), nutzer, frage, ziel["model"],
             fid, auftrag)).lastrowid
    return aid, ziel


def analyse_darf_senden(aid: int, ziel: dict) -> bool:
    """Direkt vor jedem Modellaufruf; markiert die Analyse als laufend.

    False = nicht mehr aktiv. freigabe.Gesperrt = Einstellungen oder Freigabe
    passen nicht mehr zu dem beim Start festgelegten Ziel.
    """
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        r = c.execute(f"SELECT mandate, freigabe_id FROM analysen WHERE id=? AND {_AKTIV}",
                      (aid,)).fetchone()
        if not r:
            return False
        # Genau die Freigabe vom Start: Eine neue belebt keinen alten Lauf
        if _ki_pruefen(c, r[0], ziel) != r[1]:
            raise freigabe.Gesperrt("Die Cloud-Freigabe vom Start gilt nicht mehr.")
        c.execute("UPDATE analysen SET status='laeuft' WHERE id=?", (aid,))
    return True


def analyse_setzen(aid: int, **felder) -> bool:
    """Aktive Analyse ändern. False = inzwischen beendet oder abgebrochen."""
    if "phasen" in felder:
        felder["phasen"] = json.dumps(felder["phasen"], ensure_ascii=False)
    with conn() as c:
        return c.execute(
            f"UPDATE analysen SET {', '.join(f + '=?' for f in felder)} "
            f"WHERE id=? AND {_AKTIV}", (*felder.values(), aid)).rowcount > 0


def analyse_abbrechen(aid: int, mandate: str) -> bool:
    with conn() as c:
        return c.execute(f"UPDATE analysen SET status='abgebrochen' WHERE id=? AND mandate=? "
                         f"AND {_AKTIV}", (aid, mandate)).rowcount > 0


def analysen_nach_neustart() -> None:
    with conn() as c:
        c.execute(f"UPDATE analysen SET status='abgebrochen', "
                  f"fehler='Server wurde neu gestartet' WHERE {_AKTIV}")


def analyse_aktiv(mandate: str) -> bool:
    with conn() as c:
        return c.execute(f"SELECT 1 FROM analysen WHERE mandate=? AND {_AKTIV}",
                         (mandate,)).fetchone() is not None


def analysen(mandate: str) -> list:
    with conn() as c:
        return [dict(zip(_ANALYSE, r)) for r in c.execute(
            f"SELECT {', '.join(_ANALYSE)} FROM analysen WHERE mandate=? ORDER BY id DESC",
            (mandate,))]


def analyse(aid: int, mandate: str) -> dict | None:
    felder = (*_ANALYSE, "phasen", "ergebnis", "fehler")
    with conn() as c:
        r = c.execute(f"SELECT {', '.join(felder)} FROM analysen WHERE id=? AND mandate=?",
                      (aid, mandate)).fetchone()
    if not r:
        return None
    out = dict(zip(felder, r))
    out["phasen"] = json.loads(out["phasen"])
    return out


# ------------------------------------------------------------------ KI-Ziele und Freigaben

_FREIGABE = ("id", "mandate", "endpoint", "host", "modell", "text", "nachweis", "erteilt_von",
             "erteilt_am", "widerrufen_von", "widerrufen_am", "grund")


def _ki_ziele(c) -> dict:
    return freigabe.ziele(dict(c.execute("SELECT key, value FROM settings")))


def ki_ziele() -> dict:
    with conn() as c:
        return _ki_ziele(c)


def _ki_pruefen(c, mandate: str, ziel: dict) -> int | None:
    """ID der passenden aktiven Freigabe, bei lokalem Ziel None; sonst Gesperrt.

    Auch ein neuer API-Key beendet den Lauf: Der alte kann gesperrt sein oder zu
    einem anderen Vertrag gehören.
    """
    if _ki_ziele(c)[ziel["art"]] != ziel:
        raise freigabe.Gesperrt("Die KI-Einstellungen wurden inzwischen geändert. "
                                "Bitte die Analyse neu starten.")
    if grund := freigabe.fehler(ziel):
        raise freigabe.Gesperrt(grund)
    if ziel["art"] == "lokal":
        return None
    r = c.execute("SELECT id FROM ki_freigaben WHERE mandate=? AND endpoint=? AND modell=? "
                  "AND widerrufen_am=''", (mandate, ziel["endpoint"], ziel["model"])).fetchone()
    if not r:
        raise freigabe.Gesperrt("Für diesen Fall gibt es keine gültige Cloud-Freigabe. "
                                "Ein Admin kann sie im Bereich KI-Analyse erteilen.")
    return r[0]


def ki_freigaben(mandate: str) -> list:
    """Alle Freigaben des Falls, auch widerrufene, neueste zuerst."""
    with conn() as c:
        return [dict(zip(_FREIGABE, r)) for r in c.execute(
            f"SELECT {', '.join(_FREIGABE)} FROM ki_freigaben WHERE mandate=? ORDER BY id DESC",
            (mandate,))]


def ki_freigeben(mandate: str, endpoint: str, modell: str, nachweis: str, nutzer: str) -> int:
    """Cloud-Nutzung für diesen Fall und genau das angezeigte Ziel freigeben."""
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        ziel = _ki_ziele(c)["cloud"]
        if grund := freigabe.fehler(ziel):
            raise freigabe.Gesperrt(grund)
        if (endpoint, modell) != (ziel["endpoint"], ziel["model"]):
            raise freigabe.Gesperrt("Das Cloud-Ziel wurde inzwischen geändert. "
                                    "Bitte die neuen Angaben prüfen.")
        if c.execute("SELECT 1 FROM ki_freigaben WHERE mandate=? AND endpoint=? AND modell=? "
                     "AND widerrufen_am=''", (mandate, endpoint, modell)).fetchone():
            raise freigabe.Gesperrt("Dieser Fall ist schon freigegeben.")
        # Eine ältere Version kann das Ziel geändert haben, ohne die Freigabe zu widerrufen
        _ki_widerrufen(c, nutzer, "Durch neue Freigabe ersetzt", "mandate=?", mandate)
        host = freigabe.host(ziel)
        fid = c.execute(
            "INSERT INTO ki_freigaben(mandate,endpoint,host,modell,text,nachweis,erteilt_von,"
            "erteilt_am) VALUES(?,?,?,?,?,?,?,?)",
            (mandate, endpoint, host, modell, freigabe.text(ziel), nachweis, nutzer,
             time.strftime("%Y-%m-%d %H:%M:%S"))).lastrowid
        _audit(c, nutzer, "ki-freigabe-erteilt", mandate, f"#{fid}: {host}, {modell}")
    return fid


def _ki_widerrufen(c, nutzer: str, grund: str, wo: str, *werte) -> int:
    """Aktive Freigaben widerrufen und ihre Analysen abbrechen; liefert die Anzahl."""
    rows = c.execute("SELECT id, mandate, host, modell FROM ki_freigaben "
                     f"WHERE widerrufen_am='' AND {wo}", werte).fetchall()
    for fid, mandate, host, modell in rows:
        c.execute("UPDATE ki_freigaben SET widerrufen_von=?, widerrufen_am=?, grund=? WHERE id=?",
                  (nutzer, time.strftime("%Y-%m-%d %H:%M:%S"), grund, fid))
        c.execute("UPDATE analysen SET status='abgebrochen', fehler='Cloud-Freigabe widerrufen' "
                  f"WHERE freigabe_id=? AND {_AKTIV}", (fid,))
        _audit(c, nutzer, "ki-freigabe-widerrufen", mandate,
               f"#{fid}: {host}, {modell} ({grund})")
    return len(rows)


def ki_widerrufen(mandate: str, nutzer: str, grund: str) -> int:
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        return _ki_widerrufen(c, nutzer, grund, "mandate=?", mandate)


def altdaten_entfernen(mandate: str) -> None:
    """Für neu angelegte Fälle: Eine ältere Version löscht diese Tabellen nicht mit.

    Für Übergaben entsteht hier kein Löschauftrag, denn niemand hat das Löschen bestätigt:
    Ihre Kopien können die letzten sein. Der Abgleich meldet sie als nicht zugeordnet.
    """
    with conn() as c:
        for t in ("ki_freigaben", "unterschrift_codes", "unterschriften", "uebergaben",
                  "anrechnungen", "datei_ordner", "ordner"):
            c.execute(f"DELETE FROM {t} WHERE mandate=?", (mandate,))


def ki_einstellungen_speichern(werte: dict, nutzer: str) -> int:
    """Alle Einstellungen gemeinsam speichern. Ein neues Cloud-Ziel widerruft die
    betroffenen Freigaben im selben Schritt; liefert deren Anzahl."""
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        alt = _ki_ziele(c)
        neu = freigabe.ziele(werte)
        for ziel, anderes in ((neu["lokal"], neu["cloud"]), (neu["cloud"], neu["lokal"])):
            if grund := (ziel["endpoint"] and freigabe.fehler(ziel)) or \
                    freigabe.schluessel_fehler(ziel, [*alt.values()]) or \
                    freigabe.schluessel_fehler(ziel, [anderes]):
                raise freigabe.Gesperrt(grund)
        c.executemany("INSERT INTO settings(key,value) VALUES(?,?) "
                      "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      {**werte, **{f: neu["lokal"][f] for f in freigabe.FELDER},
                       **{"cloud_" + f: neu["cloud"][f] for f in freigabe.FELDER}}.items())
        paar = neu["cloud"]["endpoint"], neu["cloud"]["model"]
        # Bei jedem Wechsel alle: Sonst gälte nach A → B → A die alte Freigabe wieder
        if paar != (alt["cloud"]["endpoint"], alt["cloud"]["model"]):
            anzahl = _ki_widerrufen(c, nutzer, "Cloud-Ziel geändert", "1")
        else:
            anzahl = _ki_widerrufen(c, nutzer, "Cloud-Ziel geändert",
                                    "(endpoint<>? OR modell<>?)", *paar)
        _audit(c, nutzer, "einstellungen", "",
               f"lokal: {freigabe.host(neu['lokal']) or '–'}, "
               f"cloud: {freigabe.host(neu['cloud']) or '–'}")
    return anzahl


# ------------------------------------------------------------------ Automatische Sicherungen

_SICHERUNG = ("id", "gestartet", "beendet", "art", "ziel_id", "datei", "sha256", "bytes",
              "schluessel", "status", "fehler", "geloescht_am")
_AUTOSICHERUNG = {"schluessel": "", "fingerabdruck": "", "ablauf": 0, "bestaetigt_am": 0,
                  "code": None, "ziel_id": "", "ziel_am": 0, "aktiv": False, "aktiv_seit": 0,
                  "warnung": "", "unbekannt": 0}


def _json_wert(c, key: str, standard: dict) -> dict:
    r = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return {**standard, **(json.loads(r[0]) if r else {})}


def _json_aendern(key: str, standard: dict, aendern):
    """aendern(cfg) passt die Einstellungen in einer Transaktion an; liefert dessen Ergebnis."""
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        cfg = _json_wert(c, key, standard)
        ergebnis = aendern(cfg)
        c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                  (key, json.dumps(cfg)))
    return ergebnis


def autosicherung() -> dict:
    with conn() as c:
        return _json_wert(c, "autosicherung", _AUTOSICHERUNG)


def autosicherung_aendern(aendern):
    return _json_aendern("autosicherung", _AUTOSICHERUNG, aendern)


def sicherungen() -> list:
    """Alle automatischen Läufe, neueste zuerst."""
    with conn() as c:
        return [dict(zip(_SICHERUNG, r)) for r in c.execute(
            f"SELECT {', '.join(_SICHERUNG)} FROM sicherungen ORDER BY id DESC")]


def sicherung_neu(art: str, ziel_id: str, schluessel: str) -> int:
    with conn() as c:
        return c.execute("INSERT INTO sicherungen(gestartet,art,ziel_id,schluessel,status) "
                         "VALUES(?,?,?,?,'laeuft')",
                         (int(time.time()), art, ziel_id, schluessel)).lastrowid


def sicherung_setzen(sid: int, **felder) -> None:
    with conn() as c:
        c.execute(f"UPDATE sicherungen SET {', '.join(f + '=?' for f in felder)} WHERE id=?",
                  (*felder.values(), sid))


def sicherungen_unterbrochen() -> None:
    """Nur aufrufen, wenn kein Lauf aktiv ist."""
    with conn() as c:
        c.execute("UPDATE sicherungen SET status='fehler', beendet=?, fehler='Unterbrochen, "
                  "z. B. durch einen Neustart' WHERE status='laeuft'", (int(time.time()),))


def letzte_loeschung() -> dict | None:
    with conn() as c:
        r = c.execute("SELECT value FROM settings WHERE key='letzte_loeschung'").fetchone()
    return json.loads(r[0]) if r else None


# ------------------------------------------------------------------ Unterschriften

_USTEXT = ("id", "art", "titel", "text", "erstellt_von", "erstellt_am", "freigegeben_von",
           "freigegeben_am", "deaktiviert_am")
_USLISTE = ("id", "art", "titel", "name", "methode", "unterschrieben_am", "erstellt_von",
            "widerrufen_am", "widerrufen_von")


def _jetzt() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def unterschrift_texte() -> list:
    with conn() as c:
        return [dict(zip(_USTEXT, r)) for r in c.execute(
            f"SELECT {', '.join(_USTEXT)} FROM unterschrift_texte ORDER BY id DESC")]


def unterschrift_text_neu(art: str, titel: str, text: str, nutzer: str) -> int:
    with conn() as c:
        tid = c.execute("INSERT INTO unterschrift_texte(art,titel,text,erstellt_von,erstellt_am) "
                        "VALUES(?,?,?,?,?)", (art, titel, text, nutzer, _jetzt())).lastrowid
        _audit(c, nutzer, "unterschrift-text-neu", "", f"#{tid}: {art}")
    return tid


def unterschrift_text_setzen(tid: int, aktion: str, nutzer: str) -> bool:
    """freigeben oder deaktivieren, je nur einmal. Deaktivieren beendet offene Codes."""
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        if aktion == "freigeben":
            n = c.execute("UPDATE unterschrift_texte SET freigegeben_von=?, freigegeben_am=? "
                          "WHERE id=? AND freigegeben_am=''", (nutzer, _jetzt(), tid)).rowcount
        else:
            n = c.execute(f"UPDATE unterschrift_texte SET deaktiviert_am=? "
                          f"WHERE id=? AND {_FREIGEGEBEN}", (_jetzt(), tid)).rowcount
            c.execute("DELETE FROM unterschrift_codes WHERE text_id=?", (tid,))
        if n:
            _audit(c, nutzer, f"unterschrift-text-{aktion}", "", f"#{tid}")
    return n > 0


def unterschrift_code_neu(mandate: str, hash_: str, text_id: int, name: str, bis: int,
                          nutzer: str) -> bool:
    """Ersetzt einen offenen Code dieses Falls. False = Text ist nicht freigegeben."""
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        r = c.execute(f"SELECT art FROM unterschrift_texte WHERE id=? AND {_FREIGEGEBEN}",
                      (text_id,)).fetchone()
        if not r:
            return False
        # Der Trigger fall_geloescht braucht diese Zeile, auch bei sehr alten Fällen
        c.execute("INSERT OR IGNORE INTO mandate_meta(mandate) VALUES(?)", (mandate,))
        c.execute("INSERT OR REPLACE INTO unterschrift_codes(mandate,hash,text_id,name,bis,"
                  "erstellt_von) VALUES(?,?,?,?,?,?)", (mandate, hash_, text_id, name, bis, nutzer))
        _audit(c, nutzer, "unterschrift-code", mandate, f"Text #{text_id}: {r[0]}")
    return True


def _vorgang(c, wo: str, wert: str) -> dict | None:
    """Offener, nicht abgelaufener Code mit freigegebenem Text. Abgelaufene werden gelöscht."""
    jetzt = int(time.time())
    # Obere Grenze: Eine zurückgestellte Uhr verlängert keinen Code
    c.execute("DELETE FROM unterschrift_codes WHERE bis<=? OR bis>?", (jetzt, jetzt + 15 * 60))
    r = c.execute("SELECT k.mandate, k.text_id, k.name, k.bis, k.erstellt_von, t.art, t.titel, "
                  "t.text FROM unterschrift_codes k JOIN unterschrift_texte t ON t.id=k.text_id "
                  f"WHERE k.{wo}=? AND t.freigegeben_am<>'' AND t.deaktiviert_am=''",
                  (wert,)).fetchone()
    return dict(zip(("mandate", "text_id", "name", "bis", "erstellt_von", "art", "titel",
                     "text"), r)) if r else None


def unterschrift_vorgang(hash_: str) -> dict | None:
    with conn() as c:
        return _vorgang(c, "hash", hash_)


def unterschrift_offen(mandate: str) -> dict | None:
    """Für die Anzeige im Fall, ohne den Code."""
    with conn() as c:
        v = _vorgang(c, "mandate", mandate)
    return {k: v[k] for k in ("titel", "art", "name", "bis")} if v else None


def unterschrift_code_beenden(mandate: str, nutzer: str, hash_: str | None = None) -> bool:
    """Offenen Code des Falls beenden, mit hash_ nur genau diesen."""
    with conn() as c:
        n = c.execute("DELETE FROM unterschrift_codes WHERE mandate=? AND hash=COALESCE(?, hash)",
                      (mandate, hash_)).rowcount
        if n:
            _audit(c, nutzer, "unterschrift-beendet", mandate)
    return n > 0


def unterschrift_speichern(hash_: str, methode: str, bild: bytes | None) -> bool:
    """Code verbrauchen und Unterschrift speichern, beides in einer Transaktion."""
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        v = _vorgang(c, "hash", hash_)
        if not v:
            return False
        c.execute("DELETE FROM unterschrift_codes WHERE hash=?", (hash_,))
        uid = c.execute(
            "INSERT INTO unterschriften(mandate,text_id,art,titel,text,name,methode,bild,"
            "unterschrieben_am,erstellt_von) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (v["mandate"], v["text_id"], v["art"], v["titel"], v["text"], v["name"], methode,
             bild, _jetzt(), v["erstellt_von"])).lastrowid
        _audit(c, "unterschrift", "unterschrift-erfasst", v["mandate"],
               f"#{uid}: {v['art']}, {methode}")
    return True


def unterschriften(mandate: str) -> list:
    """Ohne Text und Bild, neueste zuerst."""
    with conn() as c:
        return [dict(zip(_USLISTE, r)) for r in c.execute(
            f"SELECT {', '.join(_USLISTE)} FROM unterschriften WHERE mandate=? ORDER BY id DESC",
            (mandate,))]


def unterschrift(uid: int, mandate: str) -> dict | None:
    felder = (*_USLISTE, "text_id", "text", "bild")
    with conn() as c:
        r = c.execute(f"SELECT {', '.join(felder)} FROM unterschriften WHERE id=? AND mandate=?",
                      (uid, mandate)).fetchone()
    return dict(zip(felder, r)) if r else None


def unterschrift_widerrufen(uid: int, mandate: str, nutzer: str) -> bool:
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        r = c.execute("SELECT art, methode FROM unterschriften WHERE id=? AND mandate=? "
                      "AND art<>'kenntnis' AND widerrufen_am=''", (uid, mandate)).fetchone()
        if not r:
            return False
        c.execute("UPDATE unterschriften SET widerrufen_am=?, widerrufen_von=? WHERE id=?",
                  (_jetzt(), nutzer, uid))
        _audit(c, nutzer, "unterschrift-widerrufen", mandate, f"#{uid}: {r[0]}, {r[1]}")
    return True


# ------------------------------------------------------------------ Paperless

_PAPERLESS = {"aktiv": False, "zugang": "", "angehalten": False, "abgleich": None}
_UEBERGABE = ("fee_id", "mandate", "datei", "zustand", "zugang", "sha256", "task_id",
              "paperless_id", "versuche", "fehler", "hinweis", "erstellt", "gesendet", "geprueft")
_LOESCHUNG = ("fee_id", "zugang", "task_id", "paperless_id", "gesendet", "erstellt",
              "versuche", "fehler", "geprueft", "geloescht")
# Nach jeder Prüfung länger warten (höchstens eine Stunde). So hält ein Problemfall die
# anderen nicht auf. Zeiten in der Zukunft: Die Uhr wurde verstellt.
_FAELLIG = ("(geprueft + MIN(3600, 10 * versuche) <= unixepoch() OR geprueft > unixepoch()) "
            "ORDER BY geprueft, erstellt LIMIT 20")


def paperless() -> dict:
    with conn() as c:
        return _json_wert(c, "paperless", _PAPERLESS)


def paperless_aendern(aendern):
    return _json_aendern("paperless", _PAPERLESS, aendern)


def _uebergaben(c, wo: str, *werte) -> list:
    return [dict(zip(_UEBERGABE, r)) for r in c.execute(
        f"SELECT {', '.join(_UEBERGABE)} FROM uebergaben WHERE {wo}", werte)]


def _loeschungen(c, wo: str, *werte) -> list:
    return [dict(zip(_LOESCHUNG, r)) for r in c.execute(
        f"SELECT {', '.join(_LOESCHUNG)} FROM paperless_loeschungen WHERE {wo}", werte)]


def uebergaben(mandate: str) -> dict:
    """Dateiname → Übergabe."""
    with conn() as c:
        return {u["datei"]: u for u in _uebergaben(c, "mandate=?", mandate)}


def uebergabe(fee_id: str) -> dict | None:
    with conn() as c:
        return next(iter(_uebergaben(c, "fee_id=?", fee_id)), None)


def paperless_alles() -> tuple:
    """(Übergaben, Löschaufträge) als gemeinsamer Stand: Beim Löschen eines Falls wird
    aus einer Übergabe ein Löschauftrag."""
    with conn() as c:
        c.execute("BEGIN")
        return _uebergaben(c, "1 ORDER BY erstellt"), _loeschungen(c, "1 ORDER BY erstellt")


def uebergaben_faellig(zugang: str, senden: bool) -> list:
    zustaende = "'gesendet','unklar'" + (",'wartet'" if senden else "")
    with conn() as c:
        return _uebergaben(c, f"zugang=? AND zustand IN ({zustaende}) AND {_FAELLIG}", zugang)


def loeschungen_faellig(zugang: str) -> list:
    with conn() as c:
        return _loeschungen(c, f"zugang=? AND geloescht=0 AND {_FAELLIG}", zugang)


def paperless_sofort() -> None:
    """Alles Offene gilt sofort wieder als fällig, z. B. nach einem behobenen Fehler."""
    with conn() as c:
        c.execute("UPDATE uebergaben SET versuche=0 WHERE zustand<>'vorhanden'")
        c.execute("UPDATE paperless_loeschungen SET versuche=0 WHERE geloescht=0")


def uebergabe_neu(mandate: str, datei: str, fee_id: str, nutzer: str = "") -> bool:
    """Original vormerken. False = ausgeschaltet, oder es gibt schon eine Übergabe.

    Der Aufrufer hält fall_sperre und hat darunter geprüft, dass der Fall aktiv ist.
    Mit nutzer (von Hand) ersetzt sie eine abgelehnte oder gesperrte Übergabe. Für deren
    FEE-ID entsteht ein Löschauftrag, falls doch noch eine Kopie auftaucht.
    """
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        cfg = _json_wert(c, "paperless", _PAPERLESS)
        if not cfg["aktiv"]:
            return False
        for alt in _uebergaben(c, "mandate=? AND datei=?", mandate, datei):
            if not nutzer or alt["zustand"] not in ("abgelehnt", "gesperrt"):
                return False
            c.execute("INSERT INTO paperless_loeschungen(fee_id,zugang,task_id,paperless_id,"
                      "gesendet,erstellt) SELECT fee_id,zugang,task_id,paperless_id,gesendet,"
                      "unixepoch() FROM uebergaben WHERE fee_id=?", (alt["fee_id"],))
            c.execute("DELETE FROM uebergaben WHERE fee_id=?", (alt["fee_id"],))
        if mandate:  # der Auslöser für Löschaufträge braucht diese Zeile
            c.execute("INSERT OR IGNORE INTO mandate_meta(mandate) VALUES(?)", (mandate,))
        c.execute("INSERT INTO uebergaben(fee_id,mandate,datei,zustand,zugang,erstellt) "
                  "VALUES(?,?,?,'wartet',?,unixepoch())", (fee_id, mandate, datei, cfg["zugang"]))
        if nutzer:
            _audit(c, nutzer, "paperless-vorgemerkt", mandate, datei)
    return True


def uebergabe_senden(fee_id: str, sha256: str) -> bool:
    """Direkt vor dem Senden. Danach gilt die Datei als vielleicht angekommen."""
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        cfg = _json_wert(c, "paperless", _PAPERLESS)
        return cfg["aktiv"] and not cfg["angehalten"] and c.execute(
            "UPDATE uebergaben SET zustand='gesendet', sha256=?, gesendet=unixepoch(), "
            "fehler='', versuche=0, geprueft=unixepoch() WHERE fee_id=? AND zustand='wartet'",
            (sha256, fee_id)).rowcount > 0


def uebergabe_setzen(u: dict, **felder) -> None:
    """Nur ändern, wenn u noch den gelesenen Zustand hat. Ein neuer Zustand kommt ins Protokoll.

    Alles in einer Transaktion: Wurde der Fall inzwischen gelöscht, darf auch kein
    Protokolleintrag mit seinem Namen mehr entstehen.
    """
    if (neu := felder.get("zustand", u["zustand"])) != u["zustand"]:
        felder["versuche"] = 0
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        if c.execute(f"UPDATE uebergaben SET {', '.join(f + '=?' for f in felder)} "
                     "WHERE fee_id=? AND zustand=?",
                     (*felder.values(), u["fee_id"], u["zustand"])).rowcount:
            if neu != u["zustand"]:
                _audit(c, "System", f"paperless-{neu}", u["mandate"], u["datei"])
        elif "task_id" in felder:  # Fall während des Sendens gelöscht
            c.execute("UPDATE paperless_loeschungen SET task_id=? WHERE fee_id=?",
                      (felder["task_id"], u["fee_id"]))


def geprueft(tabelle: str, fee_id: str) -> None:
    """Vor jedem Versuch, damit ein Absturz nicht immer denselben Eintrag trifft."""
    assert tabelle in ("uebergaben", "paperless_loeschungen")
    with conn() as c:
        c.execute(f"UPDATE {tabelle} SET versuche=versuche+1, geprueft=unixepoch() "
                  "WHERE fee_id=?", (fee_id,))


def loeschung_setzen(fee_id: str, fehler: str = "", geloescht: bool = False) -> None:
    with conn() as c:
        c.execute("UPDATE paperless_loeschungen SET fehler=?, geloescht=? * unixepoch() "
                  "WHERE fee_id=?", (fehler, geloescht, fee_id))
        if geloescht:
            _audit(c, "System", "paperless-geloescht", "", fee_id)


def loeschung_wieder_oeffnen(fee_id: str) -> None:
    with conn() as c:
        c.execute("UPDATE paperless_loeschungen SET geloescht=0, versuche=0, "
                  "fehler='Eine Kopie ist nachträglich aufgetaucht' "
                  "WHERE fee_id=? AND geloescht>0", (fee_id,))


# ------------------------------------------------------------------ Ordner je Fall

# Feste Ordner: (Kennung, Name). Nicht umbenenn- oder löschbar.
FESTE_ORDNER = (("eingang", "Eingang"), ("schriftverkehr", "Schriftverkehr"),
                ("gericht", "Gericht/Behörde"), ("vertraege", "Verträge & Belege"),
                ("rechnungen", "Rechnungen"), ("papierkorb", "Papierkorb"))
ORDNER_TIEFE = 3


class OrdnerBelegt(Exception):
    """Der Ordner enthält noch Dateien oder Unterordner."""


def _feste_ordner(c, mandate: str) -> None:
    c.executemany("INSERT OR IGNORE INTO ordner(mandate,name,fest) VALUES(?,?,?)",
                  [(mandate, name, fest) for fest, name in FESTE_ORDNER])


def ordner_liste(mandate: str) -> list:
    """Alle Ordner des Falls, feste zuerst. Legt fehlende feste Ordner an (auch für Altbestand).

    Der Aufrufer hält fall_sperre und hat darunter geprüft, dass der Fall aktiv ist.
    """
    with conn() as c:
        _feste_ordner(c, mandate)
        rows = c.execute("SELECT id, name, fest, eltern FROM ordner WHERE mandate=?",
                         (mandate,)).fetchall()
    reihe = [f for f, _ in FESTE_ORDNER]
    rows.sort(key=lambda r: (reihe.index(r[2]) if r[2] else len(reihe), r[1].casefold()))
    return [{"id": i, "name": n, "fest": f, "eltern": e} for i, n, f, e in rows]


def ordner_name(name: str) -> str:
    name = (name or "").strip()
    if not 1 <= len(name) <= 60:
        raise ValueError("Der Ordnername muss 1 bis 60 Zeichen lang sein.")
    if any(z in "/\\" or not z.isprintable() for z in name):
        raise ValueError("Der Ordnername darf keine Schrägstriche (/ \\) "
                         "oder Steuerzeichen enthalten.")
    return name


def _ordner(c, mandate: str, oid) -> tuple:
    """(id, name, fest, eltern) eines Ordners dieses Falls, sonst LookupError."""
    row = c.execute("SELECT id, name, fest, eltern FROM ordner WHERE id=? AND mandate=?",
                    (oid, mandate)).fetchone()
    if not row:
        raise LookupError("Ordner nicht gefunden")
    return row


def _name_frei(c, mandate: str, eltern, name: str, ausser=None) -> None:
    for oid, n in c.execute("SELECT id, name FROM ordner WHERE mandate=? AND eltern IS ?",
                            (mandate, eltern)):
        if oid != ausser and n.casefold() == name.casefold():
            raise ValueError(f"Hier gibt es schon einen Ordner „{n}“.")


def ordner_neu(mandate: str, name: str, eltern: int | None) -> int:
    name = ordner_name(name)
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        _feste_ordner(c, mandate)
        tiefe, oben = 1, eltern
        while oben is not None:
            _, _, fest, oben_neu = _ordner(c, mandate, oben)
            if fest == "papierkorb":
                raise ValueError("Im Papierkorb lassen sich keine Ordner anlegen.")
            tiefe, oben = tiefe + 1, oben_neu
        if tiefe > ORDNER_TIEFE:
            raise ValueError(f"Ordner lassen sich höchstens {ORDNER_TIEFE} Ebenen tief anlegen.")
        _name_frei(c, mandate, eltern, name)
        return c.execute("INSERT INTO ordner(mandate,name,eltern) VALUES(?,?,?)",
                         (mandate, name, eltern)).lastrowid


def ordner_umbenennen(mandate: str, oid: int, name: str) -> str:
    """Liefert den alten Namen."""
    name = ordner_name(name)
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        _, alt, fest, eltern = _ordner(c, mandate, oid)
        if fest:
            raise ValueError("Feste Ordner lassen sich nicht umbenennen.")
        _name_frei(c, mandate, eltern, name, ausser=oid)
        c.execute("UPDATE ordner SET name=? WHERE id=?", (name, oid))
    return alt


def ordner_loeschen(mandate: str, oid: int, vorhanden: set) -> str:
    """Nur leere eigene Ordner. vorhanden: Namen der Originale auf der Platte. Liefert den Namen."""
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        _, name, fest, _ = _ordner(c, mandate, oid)
        if fest:
            raise ValueError("Feste Ordner lassen sich nicht löschen.")
        if c.execute("SELECT 1 FROM ordner WHERE eltern=?", (oid,)).fetchone() or any(
                d in vorhanden for (d,) in c.execute(
                    "SELECT datei FROM datei_ordner WHERE mandate=? AND ordner=?", (mandate, oid))):
            raise OrdnerBelegt
        # Zeilen von Dateien, die es nicht mehr gibt
        c.execute("DELETE FROM datei_ordner WHERE mandate=? AND ordner=?", (mandate, oid))
        c.execute("DELETE FROM ordner WHERE id=?", (oid,))
    return name


def zuordnung(mandate: str) -> dict:
    """Datei → Ordner-ID. Dateien ohne Eintrag liegen im Eingang."""
    with conn() as c:
        return dict(c.execute("SELECT datei, ordner FROM datei_ordner WHERE mandate=?", (mandate,)))


def verschieben(mandate: str, namen: list, oid: int) -> str:
    """Dateien in einen Ordner dieses Falls legen. Liefert den Ordnernamen."""
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        _, name, _, _ = _ordner(c, mandate, oid)
        c.executemany("INSERT OR REPLACE INTO datei_ordner(mandate,datei,ordner) VALUES(?,?,?)",
                      [(mandate, d, oid) for d in namen])
    return name
