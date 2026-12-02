"""Tabellen und Migrationen. Nur hinzufügen, damit die vorige Version weiter startet."""

TABELLEN = """
CREATE TABLE IF NOT EXISTS settings(
    key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users(
    name TEXT PRIMARY KEY, role TEXT NOT NULL);
-- Eigene Tabelle, denn ältere Versionen schreiben users mit genau zwei Werten.
-- start: 1 = Startpasswort, das der Nutzer erst ersetzen muss
CREATE TABLE IF NOT EXISTS passwoerter(
    name TEXT PRIMARY KEY, hash TEXT NOT NULL, start INTEGER NOT NULL);
-- Gilt auch für ältere Versionen: Sie löschen bei jeder Änderung alle Nutzer und schreiben
-- sie neu. Dann sind alle Passwörter weg. Sonst könnte ein neues Konto ein altes erben.
CREATE TRIGGER IF NOT EXISTS nutzer_geloescht AFTER DELETE ON users
    BEGIN DELETE FROM passwoerter WHERE name=OLD.name; END;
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
CREATE TABLE IF NOT EXISTS ki_freigaben(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mandate TEXT NOT NULL, endpoint TEXT NOT NULL, host TEXT NOT NULL,
    modell TEXT NOT NULL, text TEXT NOT NULL, nachweis TEXT NOT NULL,
    erteilt_von TEXT NOT NULL, erteilt_am TEXT NOT NULL,
    widerrufen_von TEXT NOT NULL DEFAULT '', widerrufen_am TEXT NOT NULL DEFAULT '',
    grund TEXT NOT NULL DEFAULT '');
-- Höchstens eine aktive Freigabe je Fall
CREATE UNIQUE INDEX IF NOT EXISTS idx_ki_freigabe_aktiv ON ki_freigaben(mandate)
    WHERE widerrufen_am='';
-- Automatische Sicherungen, ohne Fallnamen. Zeiten in Sekunden seit 1970 (0 = noch nicht)
CREATE TABLE IF NOT EXISTS sicherungen(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    gestartet INTEGER NOT NULL, beendet INTEGER NOT NULL DEFAULT 0,
    art TEXT NOT NULL, ziel_id TEXT NOT NULL,
    datei TEXT NOT NULL DEFAULT '', sha256 TEXT NOT NULL DEFAULT '',
    bytes INTEGER NOT NULL DEFAULT 0, schluessel TEXT NOT NULL,
    status TEXT NOT NULL, fehler TEXT NOT NULL DEFAULT '',
    geloescht_am INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS unterschrift_texte(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    art TEXT NOT NULL CHECK(art IN ('kenntnis','einwilligung','schweigepflicht')),
    titel TEXT NOT NULL, text TEXT NOT NULL,
    erstellt_von TEXT NOT NULL, erstellt_am TEXT NOT NULL,
    freigegeben_von TEXT NOT NULL DEFAULT '', freigegeben_am TEXT NOT NULL DEFAULT '',
    deaktiviert_am TEXT NOT NULL DEFAULT '');
CREATE TRIGGER IF NOT EXISTS unterschrift_text_unveraenderlich BEFORE UPDATE ON unterschrift_texte
    WHEN NEW.id<>OLD.id OR NEW.art<>OLD.art OR NEW.titel<>OLD.titel OR NEW.text<>OLD.text
      OR NEW.erstellt_von<>OLD.erstellt_von OR NEW.erstellt_am<>OLD.erstellt_am
      OR (OLD.freigegeben_am<>'' AND (NEW.freigegeben_am<>OLD.freigegeben_am
                                      OR NEW.freigegeben_von<>OLD.freigegeben_von))
      OR (OLD.deaktiviert_am<>'' AND NEW.deaktiviert_am<>OLD.deaktiviert_am)
    BEGIN SELECT RAISE(ABORT, 'Texte sind unveränderlich'); END;
CREATE TRIGGER IF NOT EXISTS unterschrift_text_nicht_loeschen BEFORE DELETE ON unterschrift_texte
    BEGIN SELECT RAISE(ABORT, 'Texte sind unveränderlich'); END;
-- Höchstens ein offener Code je Fall, nur als Hash. Benutzte Codes werden gelöscht.
CREATE TABLE IF NOT EXISTS unterschrift_codes(
    mandate TEXT PRIMARY KEY, hash TEXT NOT NULL UNIQUE, text_id INTEGER NOT NULL,
    name TEXT NOT NULL, bis INTEGER NOT NULL, erstellt_von TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS unterschriften(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mandate TEXT NOT NULL, text_id INTEGER NOT NULL, art TEXT NOT NULL, titel TEXT NOT NULL,
    text TEXT NOT NULL, name TEXT NOT NULL,
    methode TEXT NOT NULL CHECK((methode='gezeichnet' AND bild IS NOT NULL)
                                OR (methode='getippt' AND bild IS NULL)),
    bild BLOB, unterschrieben_am TEXT NOT NULL, erstellt_von TEXT NOT NULL,
    widerrufen_am TEXT NOT NULL DEFAULT '', widerrufen_von TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS idx_unterschriften_mandate ON unterschriften(mandate);
-- Nur ein Widerruf lässt sich eintragen, einmal und nie bei einer Empfangsbestätigung
CREATE TRIGGER IF NOT EXISTS unterschrift_unveraenderlich BEFORE UPDATE ON unterschriften
    WHEN OLD.art='kenntnis' OR OLD.widerrufen_am<>'' OR NEW.widerrufen_am=''
      OR NEW.id<>OLD.id OR NEW.mandate<>OLD.mandate OR NEW.text_id<>OLD.text_id
      OR NEW.art<>OLD.art OR NEW.titel<>OLD.titel OR NEW.text<>OLD.text OR NEW.name<>OLD.name
      OR NEW.methode<>OLD.methode OR NEW.bild IS NOT OLD.bild
      OR NEW.unterschrieben_am<>OLD.unterschrieben_am OR NEW.erstellt_von<>OLD.erstellt_von
    BEGIN SELECT RAISE(ABORT, 'Unterschriften sind unveränderlich'); END;
-- Gilt auch, wenn eine ältere Version den Fall löscht, die diese Tabellen nicht kennt.
-- Sonst könnte ein neuer Fall mit gleichem Namen die Einträge erben.
CREATE TRIGGER IF NOT EXISTS fall_geloescht AFTER DELETE ON mandate_meta
    BEGIN
        DELETE FROM ki_freigaben WHERE mandate=OLD.mandate;
        DELETE FROM unterschrift_codes WHERE mandate=OLD.mandate;
        DELETE FROM unterschriften WHERE mandate=OLD.mandate;
    END;
-- Übergaben an Paperless, eine je Original. mandate '' = Rechnung an die Kanzlei.
-- fee_id ist zufällig und in Paperless der Titel. zugang: zu welchem Paperless sie gehört.
-- Zeiten in Sekunden seit 1970 (0 = noch nicht)
CREATE TABLE IF NOT EXISTS uebergaben(
    fee_id TEXT PRIMARY KEY, mandate TEXT NOT NULL, datei TEXT NOT NULL,
    zustand TEXT NOT NULL CHECK(zustand IN
        ('wartet','gesendet','vorhanden','abgelehnt','gesperrt','unklar')),
    zugang TEXT NOT NULL, sha256 TEXT NOT NULL DEFAULT '',
    task_id TEXT NOT NULL DEFAULT '', paperless_id INTEGER NOT NULL DEFAULT 0,
    versuche INTEGER NOT NULL DEFAULT 0, fehler TEXT NOT NULL DEFAULT '',
    hinweis TEXT NOT NULL DEFAULT '', erstellt INTEGER NOT NULL,
    gesendet INTEGER NOT NULL DEFAULT 0, geprueft INTEGER NOT NULL DEFAULT 0,
    UNIQUE(mandate, datei));
-- Löschaufträge für Kopien in Paperless, bewusst ohne Fall- und Dateinamen. Erledigte bleiben
-- stehen: Taucht eine Kopie später auf, wird ihr Auftrag wieder geöffnet.
CREATE TABLE IF NOT EXISTS paperless_loeschungen(
    fee_id TEXT PRIMARY KEY, zugang TEXT NOT NULL,
    task_id TEXT NOT NULL, paperless_id INTEGER NOT NULL, gesendet INTEGER NOT NULL,
    erstellt INTEGER NOT NULL, versuche INTEGER NOT NULL DEFAULT 0,
    fehler TEXT NOT NULL DEFAULT '', geprueft INTEGER NOT NULL DEFAULT 0,
    geloescht INTEGER NOT NULL DEFAULT 0);
-- Eigener Auslöser, denn fall_geloescht gibt es in vorhandenen Datenbanken schon ohne dies.
-- Gilt auch für ältere Versionen. Nur das Löschen eines Falls erzeugt Löschaufträge.
CREATE TRIGGER IF NOT EXISTS paperless_fall_geloescht AFTER DELETE ON mandate_meta
    BEGIN
        INSERT OR IGNORE INTO paperless_loeschungen(fee_id,zugang,task_id,paperless_id,
                                                    gesendet,erstellt)
            SELECT fee_id, zugang, task_id, paperless_id, gesendet,
                   CAST(strftime('%s','now') AS INTEGER)
            FROM uebergaben WHERE mandate=OLD.mandate;
        DELETE FROM uebergaben WHERE mandate=OLD.mandate;
    END;
CREATE TABLE IF NOT EXISTS datenschutz_fassungen(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL, erstellt_von TEXT NOT NULL, erstellt_am TEXT NOT NULL,
    freigegeben_von TEXT NOT NULL DEFAULT '', freigegeben_am TEXT NOT NULL DEFAULT '',
    deaktiviert_am TEXT NOT NULL DEFAULT '');
-- Höchstens eine aktive Fassung: Alle aktiven hätten denselben Wert ''
CREATE UNIQUE INDEX IF NOT EXISTS idx_datenschutz_aktiv ON datenschutz_fassungen(deaktiviert_am)
    WHERE freigegeben_am<>'' AND deaktiviert_am='';
-- Fassungen bleiben unverändert. Freigabe und Abschalten lassen sich je einmal eintragen.
CREATE TRIGGER IF NOT EXISTS datenschutz_unveraenderlich BEFORE UPDATE ON datenschutz_fassungen
    WHEN NEW.id<>OLD.id OR NEW.text<>OLD.text OR NEW.erstellt_von<>OLD.erstellt_von
      OR NEW.erstellt_am<>OLD.erstellt_am
      OR (OLD.freigegeben_am<>'' AND (NEW.freigegeben_am<>OLD.freigegeben_am
                                      OR NEW.freigegeben_von<>OLD.freigegeben_von))
      OR (OLD.deaktiviert_am<>'' AND NEW.deaktiviert_am<>OLD.deaktiviert_am)
    BEGIN SELECT RAISE(ABORT, 'Fassungen sind unveränderlich'); END;
CREATE TRIGGER IF NOT EXISTS datenschutz_nicht_loeschen BEFORE DELETE ON datenschutz_fassungen
    BEGIN SELECT RAISE(ABORT, 'Fassungen sind unveränderlich'); END;
-- KoSIT-Prüfung eingehender XML-Rechnungen an die Kanzlei, je Datei das letzte Ergebnis (JSON)
CREATE TABLE IF NOT EXISTS kanzleirechnung_pruefungen(
    datei TEXT PRIMARY KEY, ergebnis TEXT NOT NULL);
-- Vorschussrechnung → Schlussrechnung, die sie anrechnet. Der Schlüssel erlaubt je Vorschuss
-- nur eine Anrechnung. Das Storno der Schlussrechnung löscht die Zeile, der Vorschuss ist frei.
CREATE TABLE IF NOT EXISTS anrechnungen(
    vorschuss_id INTEGER PRIMARY KEY, schluss_id INTEGER NOT NULL, mandate TEXT NOT NULL);
-- Ordner je Fall sind nur eine Zuordnung: Die Originale bleiben flach in eingang/, ihr Name
-- ist überall der Schlüssel. fest: Kennung der festen Ordner, '' = eigener Ordner.
CREATE TABLE IF NOT EXISTS ordner(
    id INTEGER PRIMARY KEY AUTOINCREMENT, mandate TEXT NOT NULL, name TEXT NOT NULL,
    eltern INTEGER, fest TEXT NOT NULL DEFAULT '');
CREATE UNIQUE INDEX IF NOT EXISTS idx_ordner_fest ON ordner(mandate, fest) WHERE fest<>'';
-- Eine Datei ohne Zeile liegt im Eingang
CREATE TABLE IF NOT EXISTS datei_ordner(
    mandate TEXT NOT NULL, datei TEXT NOT NULL, ordner INTEGER NOT NULL,
    PRIMARY KEY(mandate, datei));
-- Gilt auch für ältere Versionen, die diese Tabellen nicht kennen
CREATE TRIGGER IF NOT EXISTS ordner_fall_geloescht AFTER DELETE ON mandate_meta
    BEGIN
        DELETE FROM datei_ordner WHERE mandate=OLD.mandate;
        DELETE FROM ordner WHERE mandate=OLD.mandate;
    END;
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
    ("analysen", "freigabe_id", "INTEGER"),  # NULL = lokal
    ("analysen", "auftrag", "TEXT DEFAULT ''"),  # '' = Analyse, 'fristen' = Fristen mit KI suchen
    ("mandate_meta", "datenschutz_id", "INTEGER"),  # Hinweis, der bei der Online-Anfrage galt
    ("rechnungen", "kosit", "TEXT"),         # erstes KoSIT-Ergebnis (JSON), NULL = ungeprüft
    ("rechnungen", "art", "TEXT DEFAULT 'rechnung'"),  # rechnung | vorschuss | storno
    ("rechnungen", "storno_von", "INTEGER"),  # beim Storno: id des Originals (bleibt unverändert)
]

# Braucht Spalten aus SPALTEN, steht deshalb nicht in TABELLEN
NACH_SPALTEN = """
CREATE TRIGGER IF NOT EXISTS rechnung_kosit_unveraenderlich BEFORE UPDATE OF kosit ON rechnungen
    WHEN OLD.kosit IS NOT NULL
    BEGIN SELECT RAISE(ABORT, 'KoSIT-Ergebnisse sind unveränderlich'); END;
-- Jede Rechnung nur einmal stornieren
CREATE UNIQUE INDEX IF NOT EXISTS idx_rechnung_storno ON rechnungen(storno_von)
    WHERE storno_von IS NOT NULL;
CREATE TRIGGER IF NOT EXISTS rechnung_art_unveraenderlich BEFORE UPDATE OF art, storno_von
    ON rechnungen WHEN NEW.art IS NOT OLD.art OR NEW.storno_von IS NOT OLD.storno_von
    BEGIN SELECT RAISE(ABORT, 'Rechnungsart und Storno-Verweis sind unveränderlich'); END;
"""


def anlegen(c) -> None:
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript(TABELLEN)
    with c:
        for tabelle, spalte, typ in SPALTEN:
            if spalte not in [r[1] for r in c.execute(f"PRAGMA table_info({tabelle})")]:
                c.execute(f"ALTER TABLE {tabelle} ADD COLUMN {spalte} {typ}")
    c.executescript(NACH_SPALTEN)
