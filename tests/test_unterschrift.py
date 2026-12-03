"""Unterschriften im Fall: Texte, Codes, öffentliche Seite, Bildprüfung, Widerruf, Löschen."""
import base64
import json
import re
import sqlite3
import struct
import threading
import time
import zipfile
import zlib
from pathlib import Path

import pytest
from conftest import KANZLEI, KI, hinweis_freigeben
from fastapi.testclient import TestClient

JS = Path(__file__).resolve().parent.parent / "web" / "static" / "js"
WEG = "/api/mandates/geheimfall/unterschriften"
TEXT = {"art": "einwilligung", "titel": "Titel A", "text": "Erfundener Text <b>A</b>"}
NAME = "Erika Beispiel"
B, H = 600, 200


def _client(ip):
    from feeagent import server
    return TestClient(server.app, client=(ip, 5))


@pytest.fixture()
def tablet(test_env):
    return _client("10.0.0.70")


@pytest.fixture()
def fall(client):
    client.put("/api/kanzlei", json=KANZLEI)
    assert client.post("/api/mandates", json={"slug": "geheimfall", "anzeigename": "Geheimer Fall"}
                       ).status_code == 200
    client.post("/api/mandates/geheimfall/meta", json={"aktenzeichen": "AZ-4711"})
    return client


def _text(client, **felder):
    tid = client.post("/api/unterschrift-texte", json={**TEXT, **felder}).json()["id"]
    assert client.post(f"/api/unterschrift-texte/{tid}/freigeben",
                       json={"geprueft": True}).status_code == 200
    return tid


def _code(client, tid, slug="geheimfall"):
    r = client.post(f"/api/mandates/{slug}/unterschriften/code", json={"text_id": tid, "name": NAME})
    assert r.status_code == 200, r.text
    return r.json()["code"]


def _stueck(name, inhalt):
    return struct.pack(">I", len(inhalt)) + name + inhalt + struct.pack(">I", zlib.crc32(name + inhalt))


def _png(*, breite=B, hoehe=H, tiefe=8, farbe=6, interlace=0, strich=True, roh=None, filter_=0,
         extra=b"", idat=None, ende=b""):
    if roh is None:
        bpp = 4 if farbe == 6 else 3
        dunkel = b"\0\0\0\xff"[:bpp]
        leer = b"\0" * 4 if bpp == 4 else b"\xff" * 3
        zeile = b"".join(dunkel if strich and 100 <= x < 300 else leer for x in range(B))
        roh = b"".join(bytes([filter_]) + (zeile if y in (100, 101) else leer * B) for y in range(H))
    return (b"\x89PNG\r\n\x1a\n"
            + _stueck(b"IHDR", struct.pack(">IIBBBBB", breite, hoehe, tiefe, farbe, 0, 0, interlace))
            + extra + (idat or _stueck(b"IDAT", zlib.compress(roh))) + _stueck(b"IEND", b"") + ende)


def _b64(png):
    return base64.b64encode(png).decode()


def _senden(tablet, code, **felder):
    return tablet.post("/api/unterschrift/absenden",
                       json={"code": code, "methode": "gezeichnet", "bild": _b64(_png()), **felder})


def _anzahl(tabelle="unterschriften"):
    import feeagent.db as db
    with db.conn() as c:
        return c.execute(f"SELECT COUNT(*) FROM {tabelle}").fetchone()[0]


# ---------------------------------------------------------------- Texte

def test_texte_rollen_freigabe_und_unveraenderlich(fall):
    from conftest import konto
    import feeagent.db as db
    konto("anna")
    anna = _client("10.0.0.71")
    anna.post("/api/login", json={"username": "anna", "password": "test"})
    tid = fall.post("/api/unterschrift-texte", json=TEXT).json()["id"]
    for c, status in ((anna, 403), (_client("10.0.0.72"), 401)):
        assert c.get("/api/unterschrift-texte").status_code == status
        assert c.post("/api/unterschrift-texte", json=TEXT).status_code == status
        assert c.post(f"/api/unterschrift-texte/{tid}/freigeben",
                      json={"geprueft": True}).status_code == status
        assert c.post(f"/api/unterschrift-texte/{tid}/deaktivieren").status_code == status
    weg = f"/api/unterschrift-texte/{tid}"
    neu = {"text_id": tid, "name": NAME}
    assert fall.post(WEG + "/code", json=neu).status_code == 409  # noch nicht freigegeben
    for falsch in ({}, {"geprueft": False}):
        assert fall.post(weg + "/freigeben", json=falsch).status_code == 422
    for felder in ({"text": "Text [[offen]]"}, {"text": " "}, {"titel": "[[Titel]]"}):
        x = fall.post("/api/unterschrift-texte", json={**TEXT, **felder}).json()["id"]
        assert fall.post(f"/api/unterschrift-texte/{x}/freigeben",
                         json={"geprueft": True}).status_code == 400
    assert fall.post("/api/unterschrift-texte", json={**TEXT, "art": "cloud"}).status_code == 422
    assert fall.post(weg + "/freigeben", json={"geprueft": True}).status_code == 200
    zweiter = _text(fall, art="kenntnis")  # mehrere dürfen gleichzeitig aktiv sein
    assert {t["id"] for t in anna.get(WEG).json()["texte"]} == {tid, zweiter}
    # Alle, die den Fall bearbeiten, dürfen Codes erstellen und abbrechen
    assert anna.post(WEG + "/code", json=neu).status_code == 200
    assert anna.delete(WEG + "/code").status_code == 200
    assert fall.post(weg + "/deaktivieren").status_code == 200
    assert fall.post(weg + "/freigeben", json={"geprueft": True}).status_code == 409
    for sql in ("UPDATE unterschrift_texte SET text='x'", "UPDATE unterschrift_texte SET titel='x'",
                "UPDATE unterschrift_texte SET art='kenntnis' WHERE art<>'kenntnis'",
                f"UPDATE unterschrift_texte SET deaktiviert_am='' WHERE id={tid}",
                "DELETE FROM unterschrift_texte"):
        with pytest.raises(sqlite3.IntegrityError), db.conn() as c:
            c.execute(sql)


def test_vorlagen_nur_platzhalter(fall):
    v = fall.get("/api/unterschrift-texte").json()["vorlagen"]
    for art in ("einwilligung", "schweigepflicht"):
        assert re.sub(r"\[\[.*?\]\]", "", v[art]).strip() == ""
        for thema in ("Zweck", "Daten", "Empfänger", "Freiwilligkeit", "Folgen", "Widerruf"):
            assert thema in v[art]
    hinweis_freigeben("Aktueller Hinweis")
    kenntnis = fall.get("/api/unterschrift-texte").json()["vorlagen"]["kenntnis"]
    assert kenntnis.endswith("Aktueller Hinweis") and "[[Der Hinweis für Online-Anfragen" in kenntnis


# ---------------------------------------------------------------- Codes

def test_code_nur_als_hash_und_seite_zeigt_nur_das_noetige(fall, tablet, caplog):
    import feeagent.db as db
    from feeagent import unterschrift
    from feeagent.schluessel import ZEICHEN
    tid = _text(fall)
    code = _code(fall, tid)
    assert re.fullmatch(r"([A-Z2-9]{4}-){2}[A-Z2-9]{4}", code)
    assert len(set(ZEICHEN)) ** 12 > 2 ** 50 and not set("01IOL") & set(ZEICHEN)
    assert len({unterschrift.code_erzeugen() for _ in range(500)}) == 500
    with db.conn() as c:
        alles = "\n".join(c.iterdump())
    assert code not in alles and code.replace("-", "") not in alles
    r = tablet.post("/api/unterschrift/oeffnen", json={"code": code.lower().replace("-", " ")})
    assert r.json() == {"kanzlei": KANZLEI["name"], "art": "einwilligung", "titel": "Titel A",
                        "text": TEXT["text"], "name": NAME}
    assert r.headers["cache-control"] == "no-store" and "set-cookie" not in r.headers
    for geheim in ("geheimfall", "Geheimer Fall", "AZ-4711"):
        assert geheim not in r.text
    # Codes stehen nur im Body, nie in der Adresse
    assert tablet.get(f"/api/unterschrift/oeffnen?code={code}").status_code == 405
    assert tablet.post(f"/api/unterschrift/oeffnen?code={code}", json={}).status_code == 422
    assert _senden(tablet, code).status_code == 200
    offen = fall.get(WEG).json()
    assert offen["offen"] is None and code not in json.dumps(offen) + fall.get("/api/audit").text
    log = [a["detail"] for a in fall.get("/api/audit").json() if a["aktion"].startswith("untersch")]
    assert f"#{offen['unterschriften'][0]['id']}: einwilligung, gezeichnet" in log
    assert not any(x in str(log) for x in (NAME, "Titel A", "Erfunden"))
    assert code not in caplog.text


@pytest.mark.parametrize("ende", ["benutzt", "ersetzt", "abgebrochen", "beendet", "text",
                                  "archiviert", "abgelaufen", "uhr zurueck", "unbekannt", "ordner weg"])
def test_ungueltige_codes_sehen_alle_gleich_aus(fall, tablet, monkeypatch, ende):
    import feeagent.agent as agent
    import feeagent.db as db
    tid = _text(fall)
    code, echt = _code(fall, tid), time.time
    if ende == "benutzt":
        assert _senden(tablet, code).status_code == 200
    elif ende == "ersetzt":
        assert _code(fall, tid) != code
        assert _anzahl("unterschrift_codes") == 1
    elif ende == "abgebrochen":
        assert fall.delete(WEG + "/code").status_code == 200
        assert fall.delete(WEG + "/code").status_code == 409
    elif ende == "beendet":
        assert tablet.post("/api/unterschrift/beenden", json={"code": code}).status_code == 200
    elif ende == "text":
        fall.post(f"/api/unterschrift-texte/{tid}/deaktivieren")
        assert _anzahl("unterschrift_codes") == 0
    elif ende == "archiviert":
        assert fall.delete("/api/mandates/geheimfall").status_code == 200
        assert _anzahl("unterschrift_codes") == 0
    elif ende == "ordner weg":  # z. B. von einer älteren Version archiviert
        agent.mandate_path("geheimfall").rename(agent.MANDATE_DIR / "weg")
    elif ende in ("abgelaufen", "uhr zurueck"):
        versatz = 15 * 60 + 1 if ende == "abgelaufen" else -3600
        monkeypatch.setattr(db.time, "time", lambda: echt() + versatz)
    else:
        code = "AAAA-AAAA-AAAA"
    vorher = _anzahl()
    for weg, daten in (("oeffnen", {}), ("beenden", {}),
                       ("absenden", {"methode": "gezeichnet", "bild": _b64(_png())}),
                       ("absenden", {"methode": "gezeichnet", "bild": "kaputt"}),
                       ("absenden", {"methode": "getippt", "name": "falsch"})):
        r = tablet.post(f"/api/unterschrift/{weg}", json={"code": code, **daten})
        assert (r.status_code, r.json()) == (404, {"detail": "Der Code ist ungültig oder abgelaufen."})
    assert _anzahl() == vorher


def test_parallel_wird_genau_eine_gespeichert(fall, tablet, monkeypatch):
    from feeagent import unterschrift
    code = _code(fall, _text(fall))
    alle, echt, codes = threading.Barrier(5), unterschrift.bild_pruefen, []

    def pruefen(b):  # alle haben den Code schon geprüft, bevor einer speichert
        bild = echt(b)
        alle.wait(10)
        return bild
    monkeypatch.setattr(unterschrift, "bild_pruefen", pruefen)
    faeden = [threading.Thread(target=lambda: codes.append(_senden(tablet, code).status_code))
              for _ in range(5)]
    for f in faeden:
        f.start()
    for f in faeden:
        f.join(20)
    assert sorted(codes) == [200] + [404] * 4 and _anzahl() == 1


def test_versuche_begrenzt_ohne_lange_sperre(fall, tablet, monkeypatch):
    from feeagent import unterschrift
    code = _code(fall, _text(fall))

    def oeffnen(c, wert="FALSCH"):
        return c.post("/api/unterschrift/oeffnen", json={"code": wert}).status_code
    assert [oeffnen(tablet, code) for _ in range(15)] == [200] * 15  # richtige zählen nicht
    ergebnis = []
    faeden = [threading.Thread(target=lambda: ergebnis.append(oeffnen(tablet))) for _ in range(14)]
    for f in faeden:
        f.start()
    for f in faeden:
        f.join(20)
    assert sorted(ergebnis) == [404] * 10 + [429] * 4
    assert oeffnen(tablet, code) == 429
    zweites = _client("10.0.0.73")
    assert oeffnen(zweites, code) == 200  # andere Geräte sind nicht betroffen
    jetzt = time.monotonic()
    unterschrift._versuche.update({f"ip{i}": [jetzt] * 9 for i in range(11)})
    assert oeffnen(zweites, code) == 429  # Grenze für alle zusammen
    echt = time.monotonic
    monkeypatch.setattr(unterschrift.time, "monotonic", lambda: echt() + 61)
    assert oeffnen(zweites, code) == 200  # nach einer Minute geht es weiter
    monkeypatch.setattr(unterschrift.time, "monotonic", lambda: echt() + 301)
    assert oeffnen(tablet, code) == 200 and unterschrift._versuche in ({}, {"10.0.0.70": []})


def test_kleine_groessengrenzen(tablet):
    for weg, grenze in (("oeffnen", 1024), ("beenden", 1024), ("absenden", 300 * 1024)):
        r = tablet.post(f"/api/unterschrift/{weg}", content=b"x" * (grenze + 1))
        assert r.status_code == 413, weg
        r = tablet.post(f"/api/unterschrift/{weg}", content=iter([b" " * (grenze + 1)]),
                        headers={"Content-Type": "application/json"})
        assert r.status_code == 413, weg


# ---------------------------------------------------------------- Bild

def _bombe():
    return _png(roh=b"\0" * 60_000_000)


BOESE = {
    "kein png": lambda: b"GIF89a" + b"x" * 100,
    "bombe": _bombe,
    "falsche crc": lambda: _png()[:40] + b"\xff" + _png()[41:],
    "daten danach": lambda: _png(ende=b"geheim"),
    "zweites bild danach": lambda: _png(ende=_png()),
    "zu breit": lambda: _png(breite=60_000),
    "zu hoch": lambda: _png(hoehe=201),
    "null": lambda: _png(breite=0),
    "16 bit": lambda: _png(tiefe=16),
    "palette": lambda: _png(farbe=3),
    "interlace": lambda: _png(interlace=1),
    "unbekannt und noetig": lambda: _png(extra=_stueck(b"PLTE", b"\0" * 3)),
    "doppelter kopf": lambda: _png(extra=_png()[8:33]),
    "ohne bilddaten": lambda: _png(idat=_stueck(b"tEXt", b"x")),
    "zu wenig": lambda: _png(roh=b"\0" * 100),
    "rest im strom": lambda: _png(idat=_stueck(b"IDAT", zlib.compress(b"\0" * ((B * 4 + 1) * H)) + b"x")),
    "falscher filter": lambda: _png(filter_=5),
    "abgeschnitten": lambda: _png()[:-6],
    "riesige laenge": lambda: _png()[:33] + b"\xff\xff\xff\xffIDAT",
    "zu gross": lambda: _png(extra=_stueck(b"tEXt", b"x" * 210_000)),
}


@pytest.mark.parametrize("art", BOESE)
def test_boesartige_bilder_werden_abgelehnt(art):
    from feeagent import unterschrift
    start = time.monotonic()
    with pytest.raises(unterschrift.UnterschriftFehler):
        unterschrift.bild_pruefen(_b64(BOESE[art]()))
    assert time.monotonic() - start < 5


def test_bild_wird_neu_aufgebaut_und_leere_abgelehnt(fall, tablet):
    import feeagent.db as db
    from feeagent import unterschrift
    code = _code(fall, _text(fall))
    leer, schwarz = _png(strich=False), _png(roh=(b"\0" + b"\0\0\0\xff" * B) * H)
    for falsch in (_b64(leer), _b64(schwarz), "", "kein base64!", _b64(_png()) + "\n"):
        assert _senden(tablet, code, bild=falsch).status_code == 400
    assert _anzahl() == 0  # der Code bleibt nach einem Fehler nutzbar
    zusatz = b"".join(_stueck(n, b"GEHEIME-METADATEN") for n in (
        b"tEXt", b"iTXt", b"zTXt", b"eXIf", b"tIME", b"sRGB"))
    assert _senden(tablet, code, bild=_b64(_png(extra=zusatz))).status_code == 200
    bild = db.unterschrift(1, "geheimfall")["bild"]
    namen, pos = [], 8
    while pos < len(bild):
        laenge, name = struct.unpack(">I4s", bild[pos:pos + 8])
        namen.append(name)
        pos += 12 + laenge
    assert namen == [b"IHDR", b"IDAT", b"IEND"] and b"GEHEIM" not in bild and len(bild) < 2000
    assert struct.unpack(">IIBB", bild[16:26]) == (B, H, 1, 0)
    # Gleiches Ergebnis aus RGB wie aus RGBA
    assert unterschrift.bild_pruefen(_b64(_png(farbe=2))) == bild


@pytest.mark.parametrize("art", [1, 2, 3, 4])
def test_alle_png_filter(art):
    """Gefilterte Zeilen müssen genau die ursprünglichen Werte ergeben."""
    import random
    from feeagent import unterschrift
    zufall, zeile, bpp = random.Random(art), 24, 4
    soll = [bytes(zufall.randrange(256) for _ in range(zeile)) for _ in range(6)]
    roh, oben = b"", bytes(zeile)
    for akt in soll:
        roh += bytes([art])
        for i, wert in enumerate(akt):
            a = akt[i - bpp] if i >= bpp else 0
            b, c = oben[i], oben[i - bpp] if i >= bpp else 0
            p = a + b - c
            pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
            paeth = a if pa <= pb and pa <= pc else b if pb <= pc else c
            roh += bytes([(wert - {1: a, 2: b, 3: (a + b) // 2, 4: paeth}[art]) & 255])
        oben = akt
    assert [bytes(z) for z in unterschrift._entfiltern(roh, zeile, bpp)] == soll


# ---------------------------------------------------------------- Unterschreiben und Widerruf

def test_getippt_und_ansicht_ohne_html(fall, tablet):
    import feeagent.db as db
    code = _code(fall, _text(fall))
    assert _senden(tablet, code, methode="getippt", name="Jemand anders").status_code == 400
    assert _senden(tablet, code, methode="getippt", name="").status_code == 400
    assert _senden(tablet, code, methode="getippt", name=" erika  BEISPIEL ").status_code == 200
    u = db.unterschrift(1, "geheimfall")
    assert (u["methode"], u["bild"], u["name"]) == ("getippt", None, NAME)
    r = fall.get(f"{WEG}/1/ansicht")
    assert "&lt;b&gt;A&lt;/b&gt;" in r.text and "<b>A" not in r.text and "<img" not in r.text
    assert "Keine qualifizierte elektronische Signatur" in r.text
    _senden(tablet, _code(fall, 1))
    r = fall.get(f"{WEG}/2/ansicht")
    assert 'src="data:image/png;base64,' in r.text and "img-src 'self' data:" in \
        r.headers["content-security-policy"]
    assert "<script" not in r.text and " style=" not in r.text
    assert tablet.get(f"{WEG}/1/ansicht").status_code == 401
    fall.post("/api/mandates", json={"slug": "b", "anzeigename": "B"})
    assert fall.get("/api/mandates/b/unterschriften/1/ansicht").status_code == 404
    assert fall.post("/api/mandates/b/unterschriften/1/widerrufen").status_code == 404


def test_nicht_unterschreiben_vermerkt_nur_das_ende(fall, tablet):
    code = _code(fall, _text(fall))
    assert tablet.post("/api/unterschrift/beenden", json={"code": code}).status_code == 200
    assert _anzahl() == 0 and _anzahl("unterschrift_codes") == 0
    log = fall.get("/api/audit?mandate=geheimfall").json()[0]
    assert (log["aktion"], log["detail"]) == ("unterschrift-beendet", "")


def test_widerruf_und_unveraenderlich(fall, tablet):
    import feeagent.db as db
    for art in ("einwilligung", "kenntnis", "schweigepflicht"):
        tid = _text(fall, art=art, titel=art)
        assert _senden(tablet, _code(fall, tid)).status_code == 200
        fall.post(f"/api/unterschrift-texte/{tid}/deaktivieren")
    assert db.unterschrift(1, "geheimfall")["text"] == TEXT["text"]  # Text bleibt erhalten
    assert fall.post(f"{WEG}/2/widerrufen").status_code == 409  # Empfang
    for uid in (1, 3):
        vorher = db.unterschrift(uid, "geheimfall")
        assert fall.post(f"{WEG}/{uid}/widerrufen").status_code == 200
        assert fall.post(f"{WEG}/{uid}/widerrufen").status_code == 409
        nachher = db.unterschrift(uid, "geheimfall")
        assert nachher.pop("widerrufen_von") == "kanzleichef" and nachher.pop("widerrufen_am")
        assert nachher.items() <= vorher.items()
        assert "WIDERRUFEN" in fall.get(f"{WEG}/{uid}/ansicht").text
    for sql in ("UPDATE unterschriften SET text='x'", "UPDATE unterschriften SET bild=NULL, methode='getippt'",
                "UPDATE unterschriften SET widerrufen_am='' WHERE id=1",
                "UPDATE unterschriften SET widerrufen_am='x' WHERE id=2",
                "UPDATE unterschriften SET widerrufen_am='x', name='y' WHERE id=1"):
        with pytest.raises(sqlite3.IntegrityError), db.conn() as c:
            c.execute(sql)


def test_unterschrift_gibt_nie_cloud_frei(fall, tablet):
    fall.post("/api/settings", json={**KI, "endpoint": "", "model": "", "cloud_model": "m",
                                     "cloud_endpoint": "https://a.example/v1"})
    for art in ("einwilligung", "kenntnis", "schweigepflicht"):
        assert _senden(tablet, _code(fall, _text(fall, art=art))).status_code == 200
    assert _anzahl("ki_freigaben") == 0
    assert fall.get("/api/mandates/geheimfall/ki-freigabe").json()["aktiv"] is False
    r = fall.post("/api/mandates/geheimfall/analysen", json={
        "frage": "x", "ziel": "cloud", "extern_ok": True, "freigabe_id": 1})
    assert r.status_code == 409


# ---------------------------------------------------------------- Löschen, Export, Sicherung

def _archivieren(client):
    return client.delete("/api/mandates/geheimfall").json()["archiv"].rsplit("/", 1)[1]


def test_widerruf_im_archiv_ohne_wiederherstellen(fall, tablet):
    from conftest import konto
    from fastapi.testclient import TestClient

    import feeagent.db as db
    from feeagent import server
    for art in ("einwilligung", "kenntnis", "schweigepflicht"):
        assert _senden(tablet, _code(fall, _text(fall, art=art, titel=art))).status_code == 200
    name = _archivieren(fall)
    assert fall.post(f"{WEG}/1/widerrufen").status_code == 404  # nicht mehr aktiv
    liste = fall.get(f"/api/archiv/{name}/unterschriften").json()
    assert {u["art"] for u in liste} == {"einwilligung", "kenntnis", "schweigepflicht"}
    assert "text" not in liste[0] and "bild" not in liste[0]
    konto("otto")
    otto = TestClient(server.app, client=("127.0.0.1", 5))
    otto.post("/api/login", json={"username": "otto", "password": "test"})
    assert otto.get(f"/api/archiv/{name}/unterschriften").status_code == 403
    assert otto.post(f"/api/archiv/{name}/unterschriften/1/widerrufen").status_code == 403
    assert fall.post(f"/api/archiv/{name}/unterschriften/2/widerrufen").status_code == 409  # Empfang
    assert fall.post(f"/api/archiv/{name}/unterschriften/9/widerrufen").status_code == 404
    assert fall.post("/api/archiv/fehlt-1700000000/unterschriften/1/widerrufen").status_code == 404
    assert fall.post(f"/api/archiv/{name}/unterschriften/1/widerrufen").status_code == 200
    assert fall.post(f"/api/archiv/{name}/unterschriften/1/widerrufen").status_code == 409
    assert db.unterschrift(1, "geheimfall")["widerrufen_von"] == "kanzleichef"
    assert [a["name"] for a in fall.get("/api/archiv").json()] == [name]  # bleibt archiviert
    # Gibt es den Namen zweimal, wäre unklar, wessen Eintrag gemeint ist
    from feeagent import agent
    zweiter = agent.MANDATE_DIR / "_archiv" / "geheimfall-1700000001"
    zweiter.mkdir()
    assert fall.post(f"/api/archiv/{name}/unterschriften/3/widerrufen").status_code == 409
    zweiter.rmdir()
    assert fall.post(f"/api/archiv/{name}/unterschriften/3/widerrufen").status_code == 200


def test_archiv_loeschen_und_gleicher_name(fall, tablet):
    import feeagent.db as db
    tid = _text(fall)
    assert _senden(tablet, _code(fall, tid)).status_code == 200
    name = _archivieren(fall)
    assert _anzahl() == 1  # Archivieren behält Unterschriften
    assert fall.post(f"/api/archiv/{name}/wiederherstellen").status_code == 200
    assert len(fall.get(WEG).json()["unterschriften"]) == 1
    name = _archivieren(fall)
    assert fall.request("DELETE", f"/api/archiv/{name}", json={
        "bestaetigung": "geheimfall", "grund": "test"}).status_code == 200
    assert _anzahl() == 0
    with db.conn() as c:  # Reste ohne Zeile in mandate_meta
        c.execute("INSERT INTO unterschriften(mandate,text_id,art,titel,text,name,methode,"
                  "unterschrieben_am,erstellt_von) VALUES('geheimfall',1,'kenntnis','','','',"
                  "'getippt','','')")
    fall.post("/api/mandates", json={"slug": "geheimfall", "anzeigename": "Neu"})
    assert _anzahl() == 0


def test_loeschen_durch_alte_version_entfernt_unterschriften(fall, tablet):
    """Eine ältere Version kennt die Tabellen nicht, löscht aber mandate_meta."""
    import feeagent.db as db
    tid = _text(fall)
    with db.conn() as c:  # sehr alter Fall ohne diese Zeile
        c.execute("DELETE FROM mandate_meta")
    assert _senden(tablet, _code(fall, tid)).status_code == 200
    _code(fall, tid)
    with db.conn() as c:
        c.execute("INSERT INTO ki_freigaben(mandate,endpoint,host,modell,text,nachweis,erteilt_von,"
                  "erteilt_am) VALUES('geheimfall','','','','','','','')")
        c.execute("DELETE FROM mandate_meta WHERE mandate='geheimfall'")
    assert [_anzahl(t) for t in ("unterschriften", "unterschrift_codes", "ki_freigaben")] == [0, 0, 0]


def test_loeschen_waehrend_des_absendens(fall, tablet, monkeypatch):
    from feeagent import unterschrift
    code, echt = _code(fall, _text(fall)), unterschrift.bild_pruefen

    def pruefen(b):  # der Code ist geprüft, die Unterschrift noch nicht gespeichert
        name = _archivieren(fall)
        assert fall.request("DELETE", f"/api/archiv/{name}", json={
            "bestaetigung": "geheimfall", "grund": "test"}).status_code == 200
        return echt(b)
    monkeypatch.setattr(unterschrift, "bild_pruefen", pruefen)
    assert _senden(tablet, code).status_code == 404
    assert _anzahl() == 0 and "geheimfall" not in fall.get("/api/audit").text


def test_archivieren_wartet_auf_das_speichern(fall, tablet, monkeypatch):
    import feeagent.db as db
    code, echt, codes, faeden = _code(fall, _text(fall)), db.unterschrift_speichern, [], []

    def speichern(*a):  # unter fall_sperre
        faeden.append(threading.Thread(
            target=lambda: codes.append(fall.delete("/api/mandates/geheimfall").status_code)))
        faeden[0].start()
        faeden[0].join(0.5)
        assert codes == []
        return echt(*a)
    monkeypatch.setattr(db, "unterschrift_speichern", speichern)
    assert _senden(tablet, code).status_code == 200
    faeden[0].join(10)
    assert codes == [200] and _anzahl() == 1


def test_export_und_sicherung(fall, tablet, tmp_path):
    import feeagent.db as db
    from feeagent import sicherung
    tid = _text(fall)
    _senden(tablet, _code(fall, tid))
    _senden(tablet, _code(fall, tid), methode="getippt", name=NAME)
    bild = db.unterschrift(1, "geheimfall")["bild"]
    _code(fall, tid)
    daten = fall.get("/api/export").json()["daten"]
    assert [u["bild"] for u in daten["unterschriften"]] == [_b64(bild), None]
    assert len(daten["unterschrift_texte"]) == 1 and "unterschrift_codes" not in daten
    datei = Path(fall.post("/api/sicherung").json()["datei"])
    assert sicherung.probe(datei)
    with zipfile.ZipFile(datei) as z:
        z.extract("feeagent.db", tmp_path / "neu")
    with sqlite3.connect(tmp_path / "neu" / "feeagent.db") as c:
        assert c.execute("SELECT bild, text FROM unterschriften ORDER BY id").fetchall() == [
            (bild, TEXT["text"]), (None, TEXT["text"])]


# ---------------------------------------------------------------- Oberfläche

def test_csp_unveraendert_und_seite_ohne_inline_code(test_env):
    r = test_env.get("/unterschrift")
    assert r.status_code == 200 and "<style" not in r.text and "<script>" not in r.text
    assert r.headers["content-security-policy"] == (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


def test_oberflaeche_speichert_keine_bewegungsdaten():
    js = (JS / "unterschrift.js").read_text(encoding="utf-8")
    for verboten in ("pressure", "tilt", "twist", "timeStamp", "getCoalescedEvents", "movementX",
                     "performance.", "Date.now", "new Date", "localStorage", "sessionStorage",
                     "document.cookie", "location.", "history."):
        assert verboten not in js, verboten
    gesendet = re.findall(r"senden\('/api/unterschrift/\w+',[^;]*", js)
    assert len(gesendet) == 3
    assert set(re.findall(r"(\w+):", " ".join(gesendet))) <= {"methode", "name", "bild"}
    ansicht = js[js.index("function zeigeVorgang"):]
    assert ansicht.index("'volltext'") < ansicht.index("gezeichnet, getippt,")
    assert "Nicht unterschreiben" in js and "Namen eintippen statt zeichnen" in js
    assert "Das ist keine Einwilligung" in js and "isSecureContext" in js


def test_oberflaeche_im_fall_nennt_die_grenzen():
    fall_js = (JS / "seiten/fall/einwilligungen.js").read_text(encoding="utf-8")
    for text in ("Keine qualifizierte elektronische Signatur. Gibt Cloud-KI nicht frei.",
                 "Eine Empfangsbestätigung ist keine Einwilligung", "Prüfen Sie die Identität selbst",
                 "isSecureContext", "u.art !== 'kenntnis' && !u.widerrufen_am"):
        assert text in fall_js
    assert "type: 'file'" not in fall_js
    assert "['Einwilligungen', einwilligungen, false," in (JS / "seiten/fall.js").read_text(encoding="utf-8")
    texte = (JS / "seiten/unterschrifttexte.js").read_text(encoding="utf-8")
    assert "FEE-Agent prüft den Text nicht rechtlich" in texte and "required: true" in texte


def test_ungueltige_bilder_zaehlen_auch_mit_richtigem_code(fall, tablet):
    """Die Bildprüfung kostet Rechenzeit: höchstens zehn Fehlversuche in fünf Minuten."""
    code = _code(fall, _text(fall))
    stati = [_senden(tablet, code, bild="kein base64!").status_code for _ in range(12)]
    assert stati == [400] * 10 + [429] * 2 and _anzahl() == 0
    assert _senden(_client("10.0.0.73"), code, bild=_b64(_png())).status_code == 200


def test_seite_behauptet_nach_404_nie_dass_nichts_gespeichert_wurde():
    """Ging nur die Antwort verloren, ist die Unterschrift gespeichert."""
    js = (JS / "unterschrift.js").read_text(encoding="utf-8")
    assert "Es wurde nichts gespeichert" not in js
    assert js.count("ende(UNKLAR)") == 2 and js.count("=> einzeln(") == 2
