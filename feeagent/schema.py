"""Tabellen und Migrationen. Nur hinzufügen, damit die vorige Version weiter startet."""

TABELLEN = """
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
CREATE TABLE IF NOT EXISTS mandate_meta(
    mandate TEXT PRIMARY KEY, aktenzeichen TEXT DEFAULT '', bemerkung TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS analysen(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mandate TEXT NOT NULL, erstellt TEXT NOT NULL, nutzer TEXT NOT NULL,
    frage TEXT NOT NULL, modell TEXT NOT NULL, status TEXT NOT NULL,
    phasen TEXT DEFAULT '[]', ergebnis TEXT DEFAULT '', fehler TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS idx_analysen_mandate ON analysen(mandate);
"""

# Nachträglich hinzugekommene Spalten: (Tabelle, Spalte, Typ)
SPALTEN = [
    ("rechnungen", "zahlstatus", "TEXT DEFAULT 'offen'"),
    ("rechnungen", "gezahlt_am", "TEXT DEFAULT ''"),
    ("rechnungen", "daten", "TEXT"),         # festgeschriebene Pflichtangaben
    ("zeiten", "rechnung_id", "INTEGER"),
    ("portal", "bis", "REAL DEFAULT 0"),     # 0: Links von vor der Befristung sind abgelaufen
    ("fristen", "auto_key", "TEXT"),         # Ursprung geprüfter Auto-Fristen
    ("mandate_meta", "anzeigename", "TEXT DEFAULT ''"),
    ("mandate_meta", "rechtsgebiet", "TEXT DEFAULT ''"),
    ("mandate_meta", "status", "TEXT DEFAULT ''"),
]


def anlegen(c) -> None:
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript(TABELLEN)
    with c:
        for tabelle, spalte, typ in SPALTEN:
            if spalte not in [r[1] for r in c.execute(f"PRAGMA table_info({tabelle})")]:
                c.execute(f"ALTER TABLE {tabelle} ADD COLUMN {spalte} {typ}")
