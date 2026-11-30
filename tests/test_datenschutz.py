"""Datenschutzhinweis für das Anfrageformular und Rechte normaler Nutzer."""
import re
import sqlite3
import threading
import time
from pathlib import Path

import pytest
from conftest import KANZLEI, hinweis_freigeben
from fastapi.testclient import TestClient

JS = Path(__file__).resolve().parent.parent / "web" / "static" / "js"
ANFRAGE = {"name": "Erika Beispiel", "email": "e@example.org", "anliegen": "Frage"}
AUS = {"aktiv": False, "id": None, "text": ""}


def _gast(ip="10.0.0.80"):
    from feeagent import server
    return TestClient(server.app, client=(ip, 5))


@pytest.fixture()
def anna(client, monkeypatch):
    """Angemeldete Nutzerin ohne Admin-Rechte."""
    import feeagent.auth as auth
    monkeypatch.setattr(auth, "pam_check", lambda u, p: True)
    client.post("/api/users", json={"username": "anna", "role": "nutzer"})
    c = _gast("10.0.0.81")
    assert c.post("/api/login", json={"username": "anna", "password": "x"}).status_code == 200
    return c


def _entwurf(client, text="Geprüfter Text"):
    return client.post("/api/datenschutz", json={"text": text}).json()["id"]


def _freigeben(client, fid, **extra):
    return client.post("/api/datenschutz/freigeben", json={"id": fid, "geprueft": True, **extra})


# ---------------------------------------------------------------- Rechte

def test_zeiten_und_protokoll_nur_admin(client, anna):
    import feeagent.db as db
    client.post("/api/mandates", json={"slug": "tf", "anzeigename": "T"})
    zeit = {"datum": "2026-11-19", "minuten": 30, "text": "t"}
    zid = anna.post("/api/mandates/tf/zeiten", json=zeit).json()["id"]
    assert anna.delete(f"/api/mandates/tf/zeiten/{zid}").status_code == 403
    assert anna.post("/api/mandates/tf/zeiten/abrechnen").status_code == 403
    assert db.zeiten_summe("tf") == {"offen_min": 30, "abgerechnet_min": 0}
    for pfad in ("/api/audit", "/api/audit?mandate=tf", "/api/audit?mandate=", "/api/export"):
        assert anna.get(pfad).status_code == 403, pfad
    # Alles andere im Fall bleibt für alle Nutzer sichtbar
    for weg in ("meta", "akte", "kontakte", "notes", "dokumente", "fristen", "zeiten",
                "rechnungen", "analysen"):
        assert anna.get(f"/api/mandates/tf/{weg}").status_code == 200, weg
    assert client.delete(f"/api/mandates/tf/zeiten/{zid}").status_code == 200
    client.post("/api/mandates/tf/zeiten", json=zeit)
    assert client.post("/api/mandates/tf/zeiten/abrechnen").json()["abgerechnet"] == 1


def test_oberflaeche_blendet_admin_aktionen_aus():
    fall = (JS / "seiten/fall.js").read_text(encoding="utf-8")
    assert "protokoll: ['Protokoll', protokoll, true]" in fall
    assert "!nurAdmin || istAdmin()" in fall
    # Auch die Adresse und die Reiter nutzen nur die gefilterte Liste
    assert "bereiche.some(([k]) => k === ctx.teile[1])" in fall and "bereiche.map(" in fall
    zeiten = (JS / "seiten/fall/abrechnung.js").read_text(encoding="utf-8")
    assert "istAdmin() && knopf('Löschen'" in zeiten
    assert "istAdmin() && summe.offen_min > 0 && knopf('Offene Zeiten" in zeiten


@pytest.mark.parametrize("aktion", [("register", "bob", "nutzer"), ("set_role", "b3n", "admin")])
def test_entfernter_nutzer_kommt_nicht_zurueck(client, monkeypatch, aktion):
    import feeagent.auth as auth
    import feeagent.db as db
    auth.register("anna", "nutzer")
    echt, faeden = db.load_users, []

    def load_users():
        stand = echt()
        if not faeden:  # zwischen Laden und Speichern entfernt jemand anna
            faeden.append(threading.Thread(target=auth.remove, args=("anna",)))
            faeden[0].start()
            faeden[0].join(0.5)
        return stand
    monkeypatch.setattr(db, "load_users", load_users)
    assert getattr(auth, aktion[0])(*aktion[1:])
    faeden[0].join(10)
    assert not faeden[0].is_alive() and "anna" not in echt()


# ---------------------------------------------------------------- Aus, bis freigegeben

def test_neu_aus_und_nur_mit_aktueller_fassung(client):
    gast = _gast()
    assert gast.get("/api/anfrage/info").json() == AUS
    assert gast.post("/api/anfrage", json=ANFRAGE).status_code == 422  # hinweis_id fehlt
    r = gast.post("/api/anfrage", json={**ANFRAGE, "hinweis_id": 1})
    assert r.status_code == 403 and "direkt Kontakt" in r.json()["detail"]
    fid = _entwurf(client, "Text\n\n<b>eins</b>")
    assert gast.get("/api/anfrage/info").json() == AUS  # ein Entwurf schaltet nichts ein
    assert gast.post("/api/anfrage", json={**ANFRAGE, "hinweis_id": fid}).status_code == 403
    assert _freigeben(client, fid).status_code == 200
    assert gast.get("/api/anfrage/info").json() == {
        "aktiv": True, "id": fid, "text": "Text\n\n<b>eins</b>"}
    assert gast.post("/api/anfrage", json={**ANFRAGE, "hinweis_id": fid}).status_code == 200
    # 400 und 422 kommen weiter vor der Prüfung des Hinweises
    assert gast.post("/api/anfrage",
                     json={**ANFRAGE, "name": " ", "hinweis_id": 99}).status_code == 400
    assert client.post("/api/datenschutz/deaktivieren").status_code == 200
    assert client.post("/api/datenschutz/deaktivieren").status_code == 409
    assert gast.get("/api/anfrage/info").json() == AUS
    assert gast.post("/api/anfrage", json={**ANFRAGE, "hinweis_id": fid}).status_code == 403


def test_alte_datenbank_bleibt_aus_und_unveraendert(client):
    import feeagent.db as db
    fid = hinweis_freigeben()
    slug = client.post("/api/anfrage", json={**ANFRAGE, "hinweis_id": fid}).json()["slug"]
    with db.conn() as c:  # Stand vor dem Update, samt altem Protokolleintrag mit Namen
        c.execute("DROP TABLE datenschutz_fassungen")
        c.execute("ALTER TABLE mandate_meta DROP COLUMN datenschutz_id")
        c.execute("DELETE FROM settings WHERE key='datenschutz_kanzlei'")
        c.execute("UPDATE audit SET detail='Erika Beispiel' WHERE aktion='mandatsanfrage'")

    def stand():
        with db.conn() as c:
            return [c.execute(f"SELECT {spalten} FROM {t} WHERE mandate=?", (slug,)).fetchall()
                    for t, spalten in (("memory", "*"), ("audit", "*"),
                                       ("mandate_meta", "mandate, " + ", ".join(db.META)))]
    vorher = stand()
    assert all(vorher) and "Erika Beispiel" in str(vorher[1])
    db._bereit.discard(db.DB_PATH)
    assert _gast().get("/api/anfrage/info").json() == AUS
    assert _gast().post("/api/anfrage", json={**ANFRAGE, "hinweis_id": fid}).status_code == 403
    assert stand() == vorher
    with db.conn() as c:
        assert c.execute("SELECT datenschutz_id FROM mandate_meta").fetchall() == [(None,)]
    assert slug in [m["slug"] for m in client.get("/api/mandates").json()]


@pytest.mark.parametrize("text", ["", " \n\t", "​", "Text [[offen]]", "nur [[", "nur ]]"])
def test_leer_oder_platzhalter_verhindern_freigabe(client, text):
    fid = _entwurf(client, text)
    assert _freigeben(client, fid).status_code == 400
    assert _gast().get("/api/anfrage/info").json() == AUS


def test_freigabe_nur_mit_bestaetigung_und_grenzen(client):
    fid = _entwurf(client)
    for falsch in ({}, {"geprueft": False}, {"geprueft": None}, {"geprueft": "true"}, {"geprueft": "ja"}):
        r = client.post("/api/datenschutz/freigeben", json={"id": fid, **falsch})
        assert r.status_code == 422, falsch
    assert _gast().get("/api/anfrage/info").json() == AUS
    assert _freigeben(client, 999).status_code == 404
    assert _freigeben(client, 2**63).status_code == 422
    assert client.post("/api/datenschutz", json={"text": "x" * 50_001}).status_code == 422
    assert client.post("/api/datenschutz", json={"text": "x" * 50_000}).status_code == 200


def test_verwaltung_nur_admin(client, anna):
    fid = _entwurf(client)
    for c, code in ((anna, 403), (_gast(), 401)):
        assert c.get("/api/datenschutz").status_code == code
        assert c.post("/api/datenschutz", json={"text": "x"}).status_code == code
        assert _freigeben(c, fid).status_code == code
        assert c.post("/api/datenschutz/deaktivieren").status_code == code
    assert [f["id"] for f in client.get("/api/datenschutz").json()["fassungen"]] == [fid]


def test_vollstaendige_liste_offener_wege(test_env):
    """Nur diese Wege gehen ohne Anmeldung, bei Unterschriften nur mit Code."""
    from feeagent import schutz, server
    assert set(schutz.OFFEN) == {"/", "/anfrage", "/api/login", "/api/anfrage", "/api/anfrage/info",
                                 "/unterschrift", "/api/unterschrift/oeffnen",
                                 "/api/unterschrift/absenden", "/api/unterschrift/beenden"}
    assert schutz.OFFENE_PFADE == ("/portal/", "/static/")
    gast, offen, alle = _gast(), set(), 0
    for pfad, methoden in server.app.openapi()["paths"].items():
        for m in methoden:
            alle += 1
            if gast.request(m.upper(), re.sub(r"\{\w+\}", "1", pfad)).status_code != 401:
                offen.add((m, pfad))
    assert alle > 50 and offen == {
        ("get", "/"), ("get", "/anfrage"), ("post", "/api/login"), ("post", "/api/anfrage"),
        ("get", "/api/anfrage/info"), ("get", "/portal/{token}"), ("get", "/unterschrift"),
        ("post", "/api/unterschrift/oeffnen"), ("post", "/api/unterschrift/absenden"),
        ("post", "/api/unterschrift/beenden")}
    for pfad in ("/api/anfrage/info/", "/api/anfrage/infos", "/api/anfrage/info/x",
                 "/api/datenschutz", "/openapi.json", "/unterschrift/", "/api/unterschrift",
                 "/api/unterschrift/oeffnen/", "/api/unterschrift-texte"):
        assert gast.get(pfad).status_code == 401, pfad


# ---------------------------------------------------------------- Vorlage

def _abschnitte(text):
    teile = re.split(r"(?m)^(\d+)\. .*\n", text)
    return {int(n): t for n, t in zip(teile[1::2], teile[2::2])}


def test_vorlage_erfindet_nichts(client):
    leer = client.get("/api/datenschutz").json()["vorlage"]
    for titel in ("Kanzleiname", "Straße und Nr.", "PLZ", "Ort", "Telefon", "E-Mail"):
        assert f"[[{titel} eintragen]]" in leer
    client.put("/api/kanzlei", json=KANZLEI)
    text = client.get("/api/datenschutz").json()["vorlage"]
    for f in ("name", "strasse", "plz", "ort", "telefon", "email"):
        assert KANZLEI[f] in text
    for f in ("ansprechpartner", "iban", "steuernummer", "ust_id"):
        assert KANZLEI[f] not in text and KANZLEI[f].replace(" ", "") not in text
    assert text.startswith("[[ENTWURF: Vor der Verwendung rechtlich prüfen lassen")
    a = _abschnitte(text)
    assert sorted(a) == list(range(1, 13))

    def ohne_platzhalter(t):
        return re.sub(r"\[\[.*?\]\]", "", t).strip()
    # DSB, Rechtsgrundlagen, Empfänger, Drittland, Automatik: nur Platzhalter
    for n in (2, 4, 5, 6, 12):
        assert "[[" in a[n] and ohne_platzhalter(a[n]) == "", n
    zeilen = [z for z in a[7].splitlines() if z]
    assert len(zeilen) == 4 and all(z.endswith(": [[Dauer oder Kriterien eintragen]]") for z in zeilen)
    for n, inhalt in ((8, "Anderer Kontaktweg: [[Kontaktweg"), (9, "Einwilligung"),
                      (10, "besonderen Situation"), (11, "[[Zuständige Aufsichtsbehörde")):
        assert inhalt in a[n], n
    assert "WIDERSPRUCHSRECHT (ART. 21" in text
    fid = _entwurf(client, text)
    assert _freigeben(client, fid).status_code == 400
    # Auch der Entwurfsvermerk allein verhindert die Freigabe
    erste, rest = text.split("\n", 1)
    assert _freigeben(client, _entwurf(client, erste + ohne_platzhalter(rest))).status_code == 400


def test_vorlage_nennt_die_pflichtfelder_des_formulars(client):
    js = (JS / "anfrage.js").read_text(encoding="utf-8")
    assert re.findall(r"feld\('[^']+', '(\w+)', \{[^}]*required: true", js) == ["name", "anliegen"]
    assert "!d.email.trim() && !d.telefon.trim()" in js
    assert ("Name, dein Anliegen und eine E-Mail-Adresse oder Telefonnummer Pflicht"
            in _abschnitte(client.get("/api/datenschutz").json()["vorlage"])[8])


# ---------------------------------------------------------------- Fassungen

def test_nur_eine_aktiv_auch_bei_gleichzeitigen_freigaben(client):
    import feeagent.db as db
    ids = [_entwurf(client, f"Fassung {i}") for i in range(8)]
    start, codes = threading.Barrier(8), []

    def lauf(fid):
        start.wait(10)
        codes.append(_freigeben(client, fid).status_code)
    faeden = [threading.Thread(target=lauf, args=(i,)) for i in ids]
    for f in faeden:
        f.start()
    for f in faeden:
        f.join(20)
    assert codes == [200] * 8
    alle = db.datenschutz_fassungen()
    assert all(f["freigegeben_am"] and f["freigegeben_von"] == "b3n" for f in alle)
    assert [f["id"] for f in alle if not f["deaktiviert_am"]] == [db.datenschutz_aktiv()["id"]]
    # Eine frühere Fassung lässt sich nicht erneut freigeben und löst nichts ab
    aktiv = db.datenschutz_aktiv()["id"]
    for fid in ids:
        assert _freigeben(client, fid).status_code == 409
    assert db.datenschutz_aktiv()["id"] == aktiv


def test_datenbank_schuetzt_fassungen(client):
    import feeagent.db as db
    alt, neu = hinweis_freigeben("eins"), hinweis_freigeben("zwei")
    entwurf = _entwurf(client, "drei")
    vorher = db.datenschutz_fassungen()
    for sql in (f"UPDATE datenschutz_fassungen SET text='x' WHERE id={entwurf}",
                f"UPDATE datenschutz_fassungen SET erstellt_von='x' WHERE id={neu}",
                f"UPDATE datenschutz_fassungen SET erstellt_am='x' WHERE id={neu}",
                f"UPDATE datenschutz_fassungen SET id=99 WHERE id={neu}",
                f"UPDATE datenschutz_fassungen SET freigegeben_von='x' WHERE id={neu}",
                f"UPDATE datenschutz_fassungen SET freigegeben_am='' WHERE id={neu}",
                f"UPDATE datenschutz_fassungen SET deaktiviert_am='' WHERE id={alt}",
                f"UPDATE datenschutz_fassungen SET freigegeben_am='x' WHERE id={entwurf}",
                f"DELETE FROM datenschutz_fassungen WHERE id={alt}"):
        with pytest.raises(sqlite3.IntegrityError), db.conn() as c:
            c.execute(sql)
    assert db.datenschutz_fassungen() == vorher


def test_geaenderte_kanzleidaten_warnen_ohne_textaenderung(client):
    client.put("/api/kanzlei", json=KANZLEI)
    fid = _entwurf(client, "Text mit Testweg 1")
    _freigeben(client, fid)
    assert client.get("/api/datenschutz").json()["geaendert"] == []
    client.put("/api/kanzlei", json={**KANZLEI, "iban": "DE02120300000000202051"})
    assert client.get("/api/datenschutz").json()["geaendert"] == []  # steht nicht im Hinweis
    client.put("/api/kanzlei", json={**KANZLEI, "strasse": "Neuer Weg 2", "telefon": ""})
    assert client.get("/api/datenschutz").json()["geaendert"] == ["Straße und Nr.", "Telefon"]
    assert _gast().get("/api/anfrage/info").json()["text"] == "Text mit Testweg 1"
    _freigeben(client, _entwurf(client, "Neu"))
    assert client.get("/api/datenschutz").json()["geaendert"] == []


# ---------------------------------------------------------------- Anfragen

def test_403_und_409_verbrauchen_keine_anfrage(client):
    from feeagent.api import faelle
    gast = _gast()
    for _ in range(6):
        assert gast.post("/api/anfrage", json={**ANFRAGE, "hinweis_id": 1}).status_code == 403
    alt, neu = hinweis_freigeben(), hinweis_freigeben("neu")
    for _ in range(6):
        assert gast.post("/api/anfrage", json={**ANFRAGE, "hinweis_id": alt}).status_code == 409
    assert faelle._anfragen == {} and client.get("/api/mandates").json() == []
    codes = [gast.post("/api/anfrage", json={**ANFRAGE, "hinweis_id": neu}).status_code
             for _ in range(6)]
    assert codes == [200] * 5 + [429]


def test_abgelaufene_ip_adressen_werden_entfernt(client):
    from feeagent.api import faelle
    fid, jetzt = hinweis_freigeben(), time.time()
    faelle._anfragen.update({"alt": [jetzt - 4000, jetzt - 3601], "halb": [jetzt - 4000, jetzt - 60],
                             "10.0.0.80": [jetzt - 3700] * 5})
    assert _gast().post("/api/anfrage", json={**ANFRAGE, "hinweis_id": fid}).status_code == 200
    assert set(faelle._anfragen) == {"halb", "10.0.0.80"}
    assert faelle._anfragen["halb"] == [jetzt - 60] and len(faelle._anfragen["10.0.0.80"]) == 1


def test_fassung_gespeichert_und_kein_name_im_protokoll(client):
    import feeagent.db as db
    fid = _entwurf(client, "GEHEIMER-TEXT")
    _freigeben(client, fid)
    slug = _gast().post("/api/anfrage", json={**ANFRAGE, "hinweis_id": fid}).json()["slug"]
    client.post("/api/datenschutz/deaktivieren")
    with db.conn() as c:
        assert c.execute("SELECT datenschutz_id FROM mandate_meta WHERE mandate=?",
                         (slug,)).fetchone() == (fid,)
    log = client.get("/api/audit").json()
    assert {a["aktion"]: a["detail"] for a in log if a["aktion"].startswith("datenschutz")} == {
        "datenschutz-entwurf": f"#{fid}", "datenschutz-freigegeben": f"#{fid}",
        "datenschutz-deaktiviert": f"#{fid}"}
    assert [a["detail"] for a in log if a["aktion"] == "mandatsanfrage"] == [
        f"Datenschutzhinweis #{fid}"]
    assert "Erika" not in str(log) and "GEHEIMER-TEXT" not in str(log)
    export = client.get("/api/export").json()["daten"]
    assert [(f["id"], f["text"]) for f in export["datenschutz_fassungen"]] == [(fid, "GEHEIMER-TEXT")]
    assert "datenschutz_kanzlei" not in [s["key"] for s in export["settings"]]


@pytest.mark.parametrize("aktion", ["deaktivieren", "freigeben"])
def test_abschalten_oder_freigeben_wartet_auf_laufende_anfrage(client, monkeypatch, aktion):
    import feeagent.agent as agent
    fid, neu = hinweis_freigeben(), _entwurf(client, "neu")
    echt, codes, waehrend, faeden = agent.create_mandate, [], [], []

    def umschalten():
        r = _freigeben(client, neu) if aktion == "freigeben" else \
            client.post("/api/datenschutz/deaktivieren")
        codes.append(r.status_code)

    def create_mandate(*a):  # der Hinweis ist geprüft, der Fall noch nicht angelegt
        faeden.append(threading.Thread(target=umschalten))
        faeden[0].start()
        faeden[0].join(0.5)
        waehrend.extend(codes)
        return echt(*a)
    monkeypatch.setattr(agent, "create_mandate", create_mandate)
    gast = _gast()
    assert gast.post("/api/anfrage", json={**ANFRAGE, "hinweis_id": fid}).status_code == 200
    faeden[0].join(10)
    assert (waehrend, codes) == ([], [200])
    ablauf = [a["aktion"] for a in reversed(client.get("/api/audit").json())]
    assert ablauf.index("mandatsanfrage") < ablauf.index(
        "datenschutz-freigegeben" if aktion == "freigeben" else "datenschutz-deaktiviert")
    assert gast.post("/api/anfrage", json={**ANFRAGE, "hinweis_id": fid}).status_code == (
        409 if aktion == "freigeben" else 403)


# ---------------------------------------------------------------- Oberfläche

def test_formular_zeigt_hinweis_vor_dem_absenden():
    from feeagent import datenschutz
    js = (JS / "anfrage.js").read_text(encoding="utf-8")
    assert "lesen('/api/anfrage/info')" in js and "hinweis_id: info.id" in js
    assert js.index("karte('Datenschutzhinweis', hinweis)") < js.index("type: 'submit'")
    assert "checkbox" not in js  # Art. 13 verlangt Information, keine Einwilligung
    assert datenschutz.AUS in js  # gleicher Text wie auf dem Server
    # Bei neuer Fassung nur den Hinweis austauschen, nicht das Formular
    konflikt = js[js.index("e.status === 409"):js.index("throw e;")]
    assert "hinweis.textContent = neu.text" in konflikt
    assert "info = neu" in konflikt and "zeige" not in konflikt and "replaceChildren" not in konflikt
    fehler = js[js.rindex("} catch (e) {"):]
    assert "zeigeFormular" not in fehler and "role: 'alert'" in fehler


def test_login_und_verwaltung_passen_zum_schalter():
    login = (JS / "seiten/anmeldung.js").read_text(encoding="utf-8")
    assert "hidden: true" in login and "anfrage.hidden = !i.aktiv" in login
    v = (JS / "seiten/verwaltung.js").read_text(encoding="utf-8")
    assert "type: 'checkbox', required: true" in v and "geprueft: r.geprueft" in v
    assert "FEE-Agent prüft ihn nicht rechtlich" in v


def test_vergleichsstand_ohne_bank_und_steuerdaten(client):
    import json

    import feeagent.datenschutz as datenschutz
    import feeagent.db as db
    db.kanzlei_set(KANZLEI)
    hinweis_freigeben()
    stand = json.loads(db.get_settings({})["datenschutz_kanzlei"])
    assert set(stand) == set(datenschutz.STAMMDATEN)
    assert datenschutz.stammdaten_geaendert() == []
