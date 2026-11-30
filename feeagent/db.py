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
import time
from datetime import date, timedelta
from pathlib import Path

DB_PATH = Path(os.environ.get(
    "FEE_DB_PATH", Path.home() / ".config" / "fee-agent" / "feeagent.db"))


def conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    DB_PATH.touch(mode=0o600)
    if DB_PATH.stat().st_mode & 0o077:  # Mandatsdaten + API-Key: nur Besitzer
        DB_PATH.chmod(0o600)
    c = sqlite3.connect(DB_PATH)
    c.execute("PRAGMA journal_mode=WAL")
    return c


def init() -> None:
    with conn() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS settings(
            key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS users(
            name TEXT PRIMARY KEY, role TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS memory(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mandate TEXT NOT NULL, t REAL, typ TEXT,
            inhalt TEXT, quelle TEXT);
        CREATE INDEX IF NOT EXISTS idx_memory_mandate ON memory(mandate);
        CREATE TABLE IF NOT EXISTS fristen(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mandate TEXT NOT NULL, datum TEXT NOT NULL,
            text TEXT NOT NULL, erledigt INTEGER DEFAULT 0);
        CREATE INDEX IF NOT EXISTS idx_fristen_mandate ON fristen(mandate, datum);
        CREATE TABLE IF NOT EXISTS kontakte(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mandate TEXT NOT NULL, rolle TEXT NOT NULL,
            name TEXT NOT NULL, kontakt TEXT DEFAULT '');
        CREATE INDEX IF NOT EXISTS idx_kontakte_mandate ON kontakte(mandate);
        CREATE TABLE IF NOT EXISTS zeiten(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mandate TEXT NOT NULL, datum TEXT NOT NULL,
            minuten INTEGER NOT NULL, text TEXT NOT NULL,
            abgerechnet INTEGER DEFAULT 0);
        CREATE INDEX IF NOT EXISTS idx_zeiten_mandate ON zeiten(mandate, datum);
        CREATE TABLE IF NOT EXISTS rechnungen(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mandate TEXT NOT NULL, nummer TEXT NOT NULL,
            datum TEXT NOT NULL, stundensatz REAL NOT NULL,
            summe_min INTEGER NOT NULL, betrag REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS empfaenger(
            mandate TEXT PRIMARY KEY, daten TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS vorlagen(
            name TEXT PRIMARY KEY, text TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS portal(
            mandate TEXT PRIMARY KEY, token TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS termine(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mandate TEXT, datum TEXT NOT NULL, uhrzeit TEXT DEFAULT '',
            titel TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS idx_termine_datum ON termine(datum);
        CREATE TABLE IF NOT EXISTS audit(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            zeit TEXT NOT NULL, user TEXT DEFAULT '', mandate TEXT DEFAULT '',
            aktion TEXT NOT NULL, detail TEXT DEFAULT '');
        CREATE INDEX IF NOT EXISTS idx_audit_mandate ON audit(mandate, zeit);
        """)
    # Migration: aktenzeichen + zahlstatus nachrüsten
    with conn() as c:
        mcols = [r[1] for r in c.execute("PRAGMA table_info(mandate_meta)")] if             c.execute("SELECT name FROM sqlite_master WHERE name='mandate_meta'").fetchone() else []
        if not mcols:
            c.execute("CREATE TABLE mandate_meta(mandate TEXT PRIMARY KEY, aktenzeichen TEXT DEFAULT '', bemerkung TEXT DEFAULT '')")
        rcols = [r[1] for r in c.execute("PRAGMA table_info(rechnungen)")]
        for col, ddl in (("zahlstatus","TEXT DEFAULT 'offen'"), ("gezahlt_am","TEXT DEFAULT ''")):
            if col not in rcols:
                c.execute(f"ALTER TABLE rechnungen ADD COLUMN {col} {ddl}")
    # Migration bestehender DBs: Spalte rechnung_id nachrüsten
    with conn() as c:
        cols = [r[1] for r in c.execute("PRAGMA table_info(zeiten)")]
        if 'rechnung_id' not in cols:
            c.execute("ALTER TABLE zeiten ADD COLUMN rechnung_id INTEGER")
    # bis=0: Portal-Links von vor der Befristung sind abgelaufen
    # auto_key: Ursprung geprüfter Auto-Fristen (sonst kämen sie beim Scan wieder)
    with conn() as c:
        for tab, col, ddl in (("portal", "bis", "REAL DEFAULT 0"),
                              ("fristen", "auto_key", "TEXT"),
                              ("rechnungen", "daten", "TEXT"),
                              ("mandate_meta", "anzeigename", "TEXT DEFAULT ''"),
                              ("mandate_meta", "rechtsgebiet", "TEXT DEFAULT ''"),
                              ("mandate_meta", "status", "TEXT DEFAULT ''")):
            if col not in [r[1] for r in c.execute(f"PRAGMA table_info({tab})")]:
                c.execute(f"ALTER TABLE {tab} ADD COLUMN {col} {ddl}")
    # Einmalige Migration alter JSON-Dateien (werden zu .bak)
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
    init()
    _import_json_file(DB_PATH.parent / "config.json", "settings", ("key", "value"))
    with conn() as c:
        return {**defaults, **dict(c.execute("SELECT key, value FROM settings"))}


def set_settings(cfg: dict) -> None:
    init()
    with conn() as c:
        c.executemany("INSERT INTO settings(key,value) VALUES(?,?) "
                      "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      cfg.items())


# ------------------------------------------------------------------ Nutzer

def load_users() -> dict:
    init()
    _import_json_file(DB_PATH.parent / "users.json", "users", ("name", "role"))
    with conn() as c:
        return {name: {"role": role} for name, role in
                c.execute("SELECT name, role FROM users")}


def save_users(users: dict) -> None:
    init()
    with conn() as c:
        c.execute("DELETE FROM users")
        c.executemany("INSERT INTO users VALUES(?,?)",
                      [(k, v["role"]) for k, v in users.items()])


# ------------------------------------------------------------------ Memory

def _mandat_key(mandate_dir: Path) -> str:
    return mandate_dir.name


def add(mandate_dir: Path, typ: str, inhalt: str, quelle: str = "master") -> dict:
    init()
    eintrag = {"t": round(time.time(), 2), "typ": typ,
               "inhalt": inhalt.strip()[:100_000], "quelle": quelle}
    with conn() as c:
        cur = c.execute(
            "INSERT INTO memory(mandate,t,typ,inhalt,quelle) VALUES(?,?,?,?,?)",
            (_mandat_key(mandate_dir), eintrag["t"], typ, eintrag["inhalt"], quelle))
        eintrag["id"] = cur.lastrowid
    return eintrag


def all_entries(mandate_dir: Path) -> list:
    init()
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
    init()
    with conn() as c:
        # Duplikatschutz: gleiche Frist (mandate+datum+textanfang) nicht doppelt
        alt = c.execute("SELECT id,datum,text,erledigt FROM fristen "
                        "WHERE mandate=? AND ((datum=? AND substr(text,1,60)=substr(?,1,60))"
                        " OR auto_key=?)",
                        (mandate, datum, text, f"{datum}|{text[:60]}")).fetchone()
        if alt:
            return {"id": alt[0], "mandate": mandate, "datum": alt[1],
                    "text": alt[2], "erledigt": alt[3], "duplikat": True}
        cur = c.execute("INSERT INTO fristen(mandate,datum,text,erledigt) "
                        "VALUES(?,?,?,0)", (mandate, datum, text))
    return {"id": cur.lastrowid, "mandate": mandate, "datum": datum,
            "text": text, "erledigt": 0}


def fristen(mandate: str) -> list:
    init()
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
    init()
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
    init()
    with conn() as c:
        return [dict(zip(("id", "mandate", "rolle", "name", "kontakt"), row))
                for row in c.execute(
                    "SELECT id,mandate,rolle,name,kontakt FROM kontakte "
                    "WHERE mandate=? ORDER BY rolle, name", (mandate,))]


def kontakt_add(mandate: str, rolle: str, name: str, kontakt: str) -> dict:
    init()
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
    init()
    with conn() as c:
        c.execute("DELETE FROM memory WHERE id=? AND mandate=? AND quelle='handnotiz'",
                  (note_id, _mandat_key(mandate_dir)))


# ------------------------------------------------------------------ Zeiten

def zeiten(mandate: str) -> list:
    init()
    with conn() as c:
        rows = c.execute("SELECT id,datum,minuten,text,abgerechnet FROM zeiten "
                         "WHERE mandate=? ORDER BY datum, id", (mandate,)).fetchall()
    return [{"id": r[0], "mandate": mandate, "datum": r[1], "minuten": r[2],
             "text": r[3], "abgerechnet": r[4]} for r in rows]


def zeit_add(mandate: str, datum: str, minuten: int, text: str) -> dict:
    init()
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
    init()
    with conn() as c:
        offen = c.execute("SELECT COALESCE(SUM(minuten),0) FROM zeiten "
                          "WHERE mandate=? AND abgerechnet=0", (mandate,)).fetchone()[0]
        abrech = c.execute("SELECT COALESCE(SUM(minuten),0) FROM zeiten "
                           "WHERE mandate=? AND abgerechnet=1", (mandate,)).fetchone()[0]
    return {"offen_min": offen, "abgerechnet_min": abrech}


def zeiten_abrechnen(mandate: str) -> int:
    """Alle offenen Zeiten als abgerechnet markieren. Rückgabe: Anzahl."""
    init()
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
    init()
    with conn() as c:
        row = c.execute("SELECT daten FROM empfaenger WHERE mandate=?", (mandate,)).fetchone()
    return json.loads(row[0]) if row else {}


def empfaenger_set(mandate: str, daten: dict) -> None:
    init()
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO empfaenger VALUES(?,?)",
                  (mandate, json.dumps(daten, ensure_ascii=False)))


def rechnung_erstellen(mandate: str, stundensatz: float, kanzlei: dict,
                       empfaenger: dict) -> dict | None:
    """Rechnung aus abgerechneten, noch nicht fakturierten Zeiten. Alle Angaben
    werden mitgespeichert: spätere Stammdaten ändern alte Rechnungen nicht."""
    from . import xrechnung
    init()
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")  # keine Doppelabrechnung bei Parallelaufruf
        rows = c.execute("SELECT id, minuten, text, datum FROM zeiten "
                         "WHERE mandate=? AND abgerechnet=1 AND rechnung_id IS NULL "
                         "ORDER BY datum, id",
                         (mandate,)).fetchall()
        if not rows:
            return None
        # Rechnungsnummern müssen kanzleiweit eindeutig sein, nicht je Mandat
        n = c.execute("SELECT COUNT(*) FROM rechnungen").fetchone()[0] + 1
        while c.execute("SELECT 1 FROM rechnungen WHERE nummer=?", (
                nummer := f"R{time.strftime('%Y%m%d')}-{n}",)).fetchone():
            n += 1
        summe_min = sum(r[1] for r in rows)
        daten = xrechnung.berechnen(
            kanzlei, empfaenger,
            [{"datum": r[3], "minuten": r[1], "text": r[2]} for r in rows],
            stundensatz, date.today())
        betrag = daten["netto"]
        cur = c.execute("INSERT INTO rechnungen(mandate,nummer,datum,stundensatz,"
                        "summe_min,betrag,daten) VALUES(?,?,?,?,?,?,?)",
                        (mandate, nummer, time.strftime("%Y-%m-%d"),
                         stundensatz, summe_min, betrag,
                         json.dumps(daten, ensure_ascii=False)))
        rid = cur.lastrowid
        c.executemany("UPDATE zeiten SET rechnung_id=? WHERE id=?",
                      [(rid, r[0]) for r in rows])
    return rechnung(rid, mandate)


def rechnungen(mandate: str) -> list:
    init()
    with conn() as c:
        return [dict(zip(("id", "mandate", "nummer", "datum", "stundensatz",
                          "summe_min", "betrag", "zahlstatus", "gezahlt_am"), row))
                for row in c.execute(
                    "SELECT id,mandate,nummer,datum,stundensatz,summe_min,betrag,zahlstatus,gezahlt_am "
                    "FROM rechnungen WHERE mandate=? ORDER BY id DESC", (mandate,))]


def rechnung(rid: int, mandate: str) -> dict | None:
    """Rechnung mit Positionen (die zugehörigen Zeiten)."""
    init()
    with conn() as c:
        row = c.execute("SELECT id,mandate,nummer,datum,stundensatz,summe_min,betrag,zahlstatus,gezahlt_am,daten "
                        "FROM rechnungen WHERE id=? AND mandate=?",
                        (rid, mandate)).fetchone()
        if not row:
            return None
        pos = c.execute("SELECT datum,minuten,text FROM zeiten "
                        "WHERE rechnung_id=? ORDER BY datum", (rid,)).fetchall()
    return {"id": row[0], "mandate": row[1], "nummer": row[2], "datum": row[3],
            "stundensatz": row[4], "summe_min": row[5], "betrag": row[6],
            "zahlstatus": row[7] or "offen", "gezahlt_am": row[8] or "",
            "daten": json.loads(row[9]) if row[9] else None,
            "positionen": [{"datum": p[0], "minuten": p[1], "text": p[2]} for p in pos]}


# ------------------------------------------------------------------ Vorlagen

def vorlagen() -> list:
    """Kanzleiweite Schriftsatz-Vorlagen (Name → Text)."""
    init()
    with conn() as c:
        return [{"name": r[0], "text": r[1]} for r in
                c.execute("SELECT name, text FROM vorlagen ORDER BY name")]


def vorlage_speichern(name: str, text: str) -> None:
    init()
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
    init()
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
    init()
    with conn() as c:
        row = c.execute("SELECT mandate FROM portal WHERE token=? AND bis>?",
                        (token, time.time())).fetchone()
    return row[0] if row else None


def alle_fristen() -> list:
    """Wiedervorlage über alle Mandate, sortiert nach Datum."""
    init()
    with conn() as c:
        rows = c.execute("SELECT id,mandate,datum,text,erledigt FROM fristen "
                         "ORDER BY datum").fetchall()
    heute = time.strftime("%Y-%m-%d")
    return [{"id": r[0], "mandate": r[1], "datum": r[2], "text": r[3],
             "erledigt": r[4], "ueberfaellig": r[2] < heute} for r in rows]


# ------------------------------------------------------------------ Mandats-Meta

META = ("aktenzeichen", "bemerkung", "anzeigename", "rechtsgebiet", "status")


def alle_meta() -> dict:
    init()
    with conn() as c:
        return {r[0]: dict(zip(META, r[1:])) for r in
                c.execute(f"SELECT mandate, {', '.join(META)} FROM mandate_meta")}


def meta(mandate: str) -> dict:
    return alle_meta().get(mandate, dict.fromkeys(META, ""))


def meta_set(mandate: str, **felder) -> None:
    """Nur übergebene Felder ändern (None = unverändert)."""
    init()
    with conn() as c:
        c.execute("INSERT OR IGNORE INTO mandate_meta(mandate) VALUES(?)", (mandate,))
        for feld in META:
            if felder.get(feld) is not None:
                c.execute(f"UPDATE mandate_meta SET {feld}=? WHERE mandate=?",
                          (felder[feld], mandate))


def mandat_loeschen(mandate: str, kennung: str) -> None:
    """Alle Einträge eines Mandats endgültig löschen. Im Protokoll bleiben nur
    Zeit, Nutzer und Aktion unter einer neutralen Kennung."""
    init()
    c = conn()
    try:
        c.execute("PRAGMA secure_delete=ON")  # gelöschte Inhalte überschreiben
        with c:
            for t in ("fristen", "kontakte", "zeiten", "rechnungen", "memory", "portal",
                      "termine", "mandate_meta", "empfaenger"):
                c.execute(f"DELETE FROM {t} WHERE mandate=?", (mandate,))
            c.execute("UPDATE audit SET mandate=?, detail='' WHERE mandate=?",
                      (kennung, mandate))
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # auch aus der WAL-Datei
    finally:
        c.close()


# ------------------------------------------------------------------ Termine

def termin_add(mandate: str | None, datum: str, uhrzeit: str, titel: str) -> dict:
    init()
    with conn() as c:
        cur = c.execute("INSERT INTO termine(mandate,datum,uhrzeit,titel) VALUES(?,?,?,?)",
                        (mandate, datum, uhrzeit, titel))
    return {"id": cur.lastrowid, "mandate": mandate, "datum": datum,
            "uhrzeit": uhrzeit, "titel": titel}


def termine_bis(datum_bis: str, mandate: str | None = None) -> list:
    init()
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
    init()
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
    init()
    with conn() as c:
        c.execute("INSERT INTO audit(zeit,user,mandate,aktion,detail) VALUES(?,?,?,?,?)",
                  (time.strftime("%Y-%m-%d %H:%M:%S"), user[:50], mandate[:100],
                   aktion[:100], detail[:500]))


def audit_liste(mandate: str = "", limit: int = 100) -> list:
    init()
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
    init()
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
