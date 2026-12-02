"""Rechnungsarten: Auslagen, RVG-Gebühren, Pauschale 7002, Vorschuss, Schlussrechnung, Storno.

Alle Daten sind erfunden. Mit echtem KoSIT-Validator nur, wenn FEE_KOSIT_JAR/KONF beim
Start von pytest gesetzt sind und java da ist (sonst übersprungen).
"""
import shutil
import sqlite3
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path

import pytest
from conftest import KOSIT, konto, stammdaten

from feeagent import db

NS = {"rsm": "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100",
      "ram": "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100",
      "qdt": "urn:un:unece:uncefact:data:standard:QualifiedDataType:100"}
URL = "/api/mandates/tf/rechnungen"
GEBUEHR = {"art": "rvg", "vv": "3100", "text": "Verfahrensgebühr", "satz": "1,3", "wert": "5.000"}
AUSLAGE = {"art": "auslage", "text": "Fahrtkosten Kfz (Nr. 7003 VV RVG)", "betrag": "12,345"}


def _fall(client, zeit=True, **kanzlei):
    client.post("/api/mandates", json={"slug": "tf", "anzeigename": "T"})
    stammdaten(client, "tf", **kanzlei)
    if zeit:
        client.post("/api/mandates/tf/zeiten",
                    json={"datum": "2026-11-19", "minuten": 25, "text": "Beratung"})
        client.post("/api/mandates/tf/zeiten/abrechnen")


def _neu(client, status=200, **body):
    r = client.post(URL, json=body)
    assert r.status_code == status, r.text
    return r.json()


def _xml(client, r):
    a = client.get(f"{URL}/{r['id']}/xrechnung")
    assert a.status_code == 200, a.text
    return ET.fromstring(a.content)


def _cent(x):
    return Decimal(x.text)


def _summen_ok(x):
    """BR-CO-10/13/15/16 und BR-S-08/09 aus der Datei nachrechnen."""
    zeilen = sum(_cent(z) for z in x.iterfind(".//ram:SpecifiedTradeSettlementLineMonetarySummation"
                                              "/ram:LineTotalAmount", NS))
    s = x.find(".//ram:SpecifiedTradeSettlementHeaderMonetarySummation", NS)
    wert = {e.tag.split("}")[1]: _cent(e) for e in s}
    steuer = x.find(".//ram:ApplicableHeaderTradeSettlement/ram:ApplicableTradeTax", NS)
    satz = Decimal(steuer.find("ram:RateApplicablePercent", NS).text)
    basis, betrag = (_cent(steuer.find(f"ram:{t}", NS)) for t in ("BasisAmount", "CalculatedAmount"))
    assert zeilen == wert["LineTotalAmount"] == wert["TaxBasisTotalAmount"] == basis
    assert betrag == wert["TaxTotalAmount"] == (basis * satz / 100).quantize(Decimal("0.01"))
    assert wert["GrandTotalAmount"] == basis + betrag
    assert wert["DuePayableAmount"] == wert["GrandTotalAmount"] - wert.get("TotalPrepaidAmount", 0)
    return wert


def _typ(x):
    return x.find("rsm:ExchangedDocument/ram:TypeCode", NS).text


def _bezuege(x):
    return [(b.find("ram:IssuerAssignedID", NS).text,
             b.find("ram:FormattedIssueDateTime/qdt:DateTimeString", NS).text)
            for b in x.iterfind(".//ram:InvoiceReferencedDocument", NS)]


# ---------------------------------------------------------------- Positionen

def test_zeiten_auslagen_rvg_und_pauschale(client):
    _fall(client)
    r = _neu(client, stundensatz=200, pauschale=True,
             positionen=[AUSLAGE, {**GEBUEHR, "betrag": "999"}])  # Client-Betrag zählt nie
    p = r["daten"]["positionen"]
    assert [x["art"] for x in p] == ["zeit", "auslage", "rvg", "pauschale"]
    # 25 Min. à 200 = 83,33; 12,345 → 12,35; 1,3 aus 354,50 = 460,85; 20 % > 20 € → 20,00
    assert [x["betrag"] for x in p] == [83.33, 12.35, 460.85, 20.0]
    assert (p[2]["satz"], p[2]["wert"]) == (1.3, 5000.0)
    assert (r["daten"]["netto"], r["daten"]["ust"], r["daten"]["brutto"]) == (576.53, 109.54, 686.07)
    x = _xml(client, r)
    assert _typ(x) == "380" and _summen_ok(x)["DuePayableAmount"] == Decimal("686.07")
    namen = [n.text for n in x.iterfind(".//ram:SpecifiedTradeProduct/ram:Name", NS)]
    assert "Nr. 3100 VV RVG: Verfahrensgebühr" in namen and any("7002" in n for n in namen)
    druck = client.get(f"{URL}/{r['id']}/druck").text
    for text in ("Nr. 3100 VV RVG: Verfahrensgebühr", "Gebührensatz 1,3, Gegenstandswert 5.000,00 €",
                 "460,85 €", "Nr. 7002 VV RVG", "686,07 €", "Stundensatz"):
        assert text in druck, text


def test_pauschale_zwanzig_prozent_nur_aus_gebuehren(client):
    _fall(client)  # Zeithonorar zählt nicht für 7002
    r = _neu(client, stundensatz=200, pauschale=True,
             positionen=[{**GEBUEHR, "satz": "0,3", "wert": "500"}])
    assert [x["betrag"] for x in r["daten"]["positionen"]] == [83.33, 15.45, 3.09]


@pytest.mark.parametrize("body,fehler", [
    ({"pauschale": True, "positionen": [AUSLAGE]}, "RVG-Gebühr"),
    ({"positionen": [{**GEBUEHR, "vv": "31"}]}, "VV-Nummer"),
    ({"positionen": [{**GEBUEHR, "satz": "11"}]}, "Gebührensatz"),
    ({"positionen": [{**GEBUEHR, "wert": "0"}]}, "Gegenstandswert"),
    ({"positionen": [{**AUSLAGE, "betrag": "-1"}]}, "Betrag"),
    ({"positionen": [{**AUSLAGE, "betrag": "abc"}]}, "Betrag"),
    ({"positionen": [{**AUSLAGE, "text": " \x01 "}]}, "Bezeichnung"),
    ({"positionen": [{"art": "vorschuss", "text": "V", "betrag": 1}]}, "Vorschussrechnung"),
    ({"art": "vorschuss", "zeiten": True, "positionen": [AUSLAGE]}, "keine Zeiten"),
])
def test_ungueltige_positionen(client, body, fehler):
    _fall(client, zeit=False)
    assert fehler in _neu(client, 400, **{"zeiten": False, **body})["detail"]
    assert client.get(URL).json() == []


def test_ohne_zeiten_kein_stundensatz_noetig(client):
    _fall(client, zeit=False)
    r = _neu(client, zeiten=False, positionen=[AUSLAGE])
    assert r["stundensatz"] == 0 and r["summe_min"] == 0 and r["daten"]["von"] is None
    x = _xml(client, r)
    assert x.find(".//ram:BillingSpecifiedPeriod", NS) is None
    assert x.find(".//ram:ActualDeliverySupplyChainEvent/ram:OccurrenceDateTime", NS) is not None
    assert "entspricht dem Rechnungsdatum" in client.get(f"{URL}/{r['id']}/druck").text
    assert "Keine Positionen" in _neu(client, 400, zeiten=False)["detail"]


@pytest.mark.parametrize("eingabe,cent", [
    ("0,005", 0.01), ("2,675", 2.68), ("1.234,565", 1234.57), ("10.5", 10.5), ("0,004", None)])
def test_rundung_je_position(client, eingabe, cent):
    """ROUND_HALF_UP auf Cent je Position (Decimal, kein Binärfehler bei 2,675)."""
    _fall(client, zeit=False)
    r = client.post(URL, json={"zeiten": False, "positionen": [{**AUSLAGE, "betrag": eingabe}]})
    if cent is None:  # 0,00 € nach Rundung: keine leere Position
        assert r.status_code == 400
        return
    assert r.status_code == 200, r.text
    assert r.json()["daten"]["positionen"][0]["betrag"] == cent


def test_summe_aus_gerundeten_positionen(client):
    """Drei Positionen à 0,335 → je 0,34, Summe 1,02 (nicht 1,005 → 1,01); USt aus der Summe."""
    _fall(client, zeit=False)
    r = _neu(client, zeiten=False, positionen=[{**AUSLAGE, "betrag": "0,335"}] * 3)
    d = r["daten"]
    assert (d["netto"], d["ust"], d["brutto"]) == (1.02, 0.19, 1.21)
    _summen_ok(_xml(client, r))


# ---------------------------------------------------------------- Vorschuss und Schlussrechnung

def _vorschuss(client, betrag="1000", bezahlt=True):
    v = _neu(client, art="vorschuss", zeiten=False,
             positionen=[{"art": "vorschuss", "text": "Vorschuss Klageverfahren", "betrag": betrag}])
    if bezahlt:
        client.post(f"{URL}/{v['id']}/zahlung?status=bezahlt")
    return v


def test_vorschussrechnung(client):
    _fall(client)
    v = _vorschuss(client)
    assert v["art"] == "vorschuss" and v["daten"]["brutto"] == 1190.0
    xv = _xml(client, v)
    assert _typ(xv) == "386" and xv.find(".//ram:BillingSpecifiedPeriod", NS) is None
    assert "Vorschuss nach § 9 RVG" in client.get(f"{URL}/{v['id']}/druck").text
    offen = _vorschuss(client, "100", bezahlt=False)
    assert "nicht bezahlt" in _neu(client, 400, stundensatz=200, vorschuesse=[offen["id"]])["detail"]


def test_schlussrechnung_zieht_vorschuss_brutto_ab(client):
    _fall(client)
    v = _vorschuss(client, "200")  # brutto 238,00
    s = _neu(client, stundensatz=200, positionen=[GEBUEHR], vorschuesse=[v["id"], v["id"]])
    d = s["daten"]
    # 83,33 + 460,85 = 544,18 netto, 103,39 USt, 647,57 brutto; − 238,00 = 409,57
    assert (d["netto"], d["ust"], d["brutto"]) == (544.18, 103.39, 647.57)
    assert (d["vorschuss_summe"], d["zahlbetrag"]) == (238.0, 409.57)
    assert [x["nummer"] for x in d["vorschuesse"]] == [v["nummer"]]  # doppelt gewählt: einmal
    x = _xml(client, s)
    w = _summen_ok(x)
    assert (w["TotalPrepaidAmount"], w["DuePayableAmount"]) == (Decimal("238.00"), Decimal("409.57"))
    assert _bezuege(x) == [(v["nummer"], v["datum"].replace("-", ""))]
    druck = client.get(f"{URL}/{s['id']}/druck").text
    for text in (f"abzüglich bezahlte Vorschussrechnung {v['nummer']}", "darin USt 38,00 €",
                 "-238,00 €", "Noch zu zahlen", "409,57 €", "Bruttobetrag abgezogen"):
        assert text in druck, text
    liste = {r["nummer"]: r for r in client.get(URL).json()}
    assert liste[v["nummer"]]["angerechnet_in"] == s["nummer"]
    # nur einmal anrechenbar
    client.post("/api/mandates/tf/zeiten", json={"datum": "2026-11-20", "minuten": 60, "text": "x"})
    client.post("/api/mandates/tf/zeiten/abrechnen")
    assert "schon angerechnet" in _neu(client, 400, stundensatz=200, vorschuesse=[v["id"]])["detail"]
    assert "angerechnet" in client.post(f"{URL}/{v['id']}/storno").json()["detail"]


def test_vorschuss_hoeher_als_rechnung_abgelehnt(client):
    _fall(client)
    v = _vorschuss(client, "5000")
    assert "höher" in _neu(client, 400, stundensatz=200, vorschuesse=[v["id"]])["detail"]
    assert client.post(URL, json={"stundensatz": 200}).status_code == 200  # Zeiten noch frei


def test_vorschuss_eines_anderen_falls_nicht_anrechenbar(client):
    _fall(client)
    v = _vorschuss(client)
    client.post("/api/mandates", json={"slug": "anders", "anzeigename": "A"})
    stammdaten(client, "anders")
    client.post("/api/mandates/anders/zeiten", json={"datum": "2026-11-19", "minuten": 60, "text": "t"})
    client.post("/api/mandates/anders/zeiten/abrechnen")
    r = client.post("/api/mandates/anders/rechnungen", json={"stundensatz": 200, "vorschuesse": [v["id"]]})
    assert r.status_code == 400 and "nicht gefunden" in r.json()["detail"]


# ---------------------------------------------------------------- Storno

def test_storno(client):
    _fall(client)
    r = _neu(client, stundensatz=200, positionen=[AUSLAGE])
    vorher = db.rechnung(r["id"], "tf")["daten"]
    s = client.post(f"{URL}/{r['id']}/storno").json()
    assert s["art"] == "storno" and s["nummer"] != r["nummer"] and s["storno_zu"] == r["nummer"]
    assert "warnung" not in s
    assert s["daten"]["positionen"] == vorher["positionen"] and s["daten"]["brutto"] == vorher["brutto"]
    assert db.rechnung(r["id"], "tf")["daten"] == vorher  # Original unverändert
    x = _xml(client, s)
    assert _typ(x) == "381" and _summen_ok(x)["GrandTotalAmount"] == Decimal(str(vorher["brutto"]))
    assert _bezuege(x) == [(r["nummer"], r["datum"].replace("-", ""))]
    druck = client.get(f"{URL}/{s['id']}/druck").text
    assert f"Storno der Rechnung {r['nummer']}" in druck and "-113,86 €" in druck
    liste = {x["nummer"]: x for x in client.get(URL).json()}
    assert liste[r["nummer"]]["storniert_durch"] == s["nummer"]
    # Zeiten sind wieder frei: korrigierte Rechnung möglich
    neu = _neu(client, stundensatz=180)
    assert neu["daten"]["positionen"][0]["text"] == "Beratung" and neu["betrag"] == 75.0
    # kein zweites Storno, kein Storno vom Storno
    assert "schon storniert" in client.post(f"{URL}/{r['id']}/storno").json()["detail"]
    assert "nicht stornieren" in client.post(f"{URL}/{s['id']}/storno").json()["detail"]
    assert client.post(f"{URL}/99999/storno").status_code == 404
    aktionen = [(a["aktion"], a["detail"]) for a in client.get("/api/audit").json()]
    assert ("rechnung-storno", f"{s['nummer']} storniert {r['nummer']}") in aktionen


def test_storno_bezahlt_warnt(client):
    _fall(client)
    r = _neu(client, stundensatz=200)
    client.post(f"{URL}/{r['id']}/zahlung?status=bezahlt")
    s = client.post(f"{URL}/{r['id']}/storno").json()
    assert "Rückzahlung selbst veranlassen" in s["warnung"]


def test_storno_schlussrechnung_gibt_vorschuss_frei(client):
    _fall(client)
    v = _vorschuss(client, "50")
    s = _neu(client, stundensatz=200, vorschuesse=[v["id"]])
    st = client.post(f"{URL}/{s['id']}/storno").json()
    x = _xml(client, st)  # Storno übernimmt auch den Abzug, verweist aber nur aufs Original
    assert _summen_ok(x)["TotalPrepaidAmount"] == Decimal("59.50")
    assert _bezuege(x) == [(s["nummer"], s["datum"].replace("-", ""))]
    assert {r["nummer"]: r for r in client.get(URL).json()}[v["nummer"]]["angerechnet_in"] is None
    assert _neu(client, stundensatz=200, vorschuesse=[v["id"]])["daten"]["zahlbetrag"] == 39.66
    # Vorschuss selbst stornieren geht erst, wenn er nicht mehr angerechnet ist
    assert client.post(f"{URL}/{v['id']}/storno").status_code == 400


def test_storno_vorschuss_nicht_mehr_anrechenbar(client):
    _fall(client)
    v = _vorschuss(client)
    assert client.post(f"{URL}/{v['id']}/storno").status_code == 200
    assert "storniert" in _neu(client, 400, stundensatz=200, vorschuesse=[v["id"]])["detail"]


def test_nur_admin_erstellt_und_storniert(client):
    from fastapi.testclient import TestClient
    from feeagent import server
    _fall(client)
    r = _neu(client, stundensatz=200)
    konto("anna")
    anna = TestClient(server.app, client=("10.0.0.52", 5))
    anna.post("/api/login", json={"username": "anna", "password": "test"})
    assert anna.post(f"{URL}/{r['id']}/storno").status_code == 403
    assert anna.post(URL, json={"zeiten": False, "positionen": [AUSLAGE]}).status_code == 403


def test_art_und_storno_verweis_unveraenderlich(client):
    _fall(client)
    r = _neu(client, stundensatz=200)
    s = client.post(f"{URL}/{r['id']}/storno").json()
    with pytest.raises(sqlite3.IntegrityError, match="unveränderlich"), db.conn() as c:
        c.execute("UPDATE rechnungen SET art='rechnung' WHERE id=?", (s["id"],))
    with pytest.raises(sqlite3.IntegrityError, match="unveränderlich"), db.conn() as c:
        c.execute("UPDATE rechnungen SET storno_von=NULL WHERE id=?", (s["id"],))
    with pytest.raises(sqlite3.IntegrityError), db.conn() as c:  # zweites Storno in der DB
        c.execute("INSERT INTO rechnungen(mandate,nummer,datum,stundensatz,summe_min,betrag,"
                  "art,storno_von) VALUES('tf','X','2026-01-01',0,0,0,'storno',?)", (r["id"],))


# ---------------------------------------------------------------- echter KoSIT-Validator

JAR, KONF = Path(KOSIT[0]), Path(KOSIT[1])


@pytest.mark.skipif(not (KOSIT[0] and shutil.which("java") and JAR.is_file()
                         and (KONF / "scenarios.xml").is_file()),
                    reason="KoSIT-Validator oder Java fehlt")
@pytest.mark.parametrize("steuer", ["19", "klein"])
def test_kosit_alle_rechnungsarten(client, monkeypatch, steuer):
    monkeypatch.setenv("FEE_KOSIT_JAR", str(JAR))
    monkeypatch.setenv("FEE_KOSIT_KONF", str(KONF))
    _fall(client, steuer=steuer)
    v = _vorschuss(client, "300")
    gemischt = _neu(client, stundensatz=200, pauschale=True,
                    positionen=[AUSLAGE, GEBUEHR, {**GEBUEHR, "vv": "3104", "text": "Terminsgebühr",
                                                   "satz": "1,2"}])
    client.post("/api/mandates/tf/zeiten", json={"datum": "2026-11-21", "minuten": 30, "text": "y"})
    client.post("/api/mandates/tf/zeiten/abrechnen")
    schluss = _neu(client, stundensatz=200, positionen=[GEBUEHR], vorschuesse=[v["id"]])
    storno = client.post(f"{URL}/{gemischt['id']}/storno").json()
    for name, r in (("Vorschuss", v), ("Zeiten+Auslagen+RVG+Pauschale", gemischt),
                    ("Schlussrechnung", schluss), ("Storno", storno)):
        k = r["kosit"]
        print(steuer, name, k["status"], k["fehler"], k["warnungen"])
        assert k["status"] == "akzeptiert" and not k["fehler"], (name, k)
        # 386 ist erlaubt, XRechnung empfiehlt aber andere Codes (BR-DE-17, nur Warnung)
        assert [w["regel"] for w in k["warnungen"]] == (["BR-DE-17"] if r is v else []), (name, k)


def test_json_zahl_mit_drei_nachkommastellen_bleibt_klein(client):
    _fall(client, zeit=False)
    r = _neu(client, zeiten=False, positionen=[{"art": "auslage", "text": "Kopien", "betrag": 1.234}])
    assert r["daten"]["netto"] == 1.23  # nicht 1234 (Tausenderpunkt nur in Texteingaben)


def test_angerechneter_vorschuss_bleibt_bezahlt(client):
    _fall(client)
    v = _vorschuss(client, "200")
    _neu(client, stundensatz=200, positionen=[GEBUEHR], vorschuesse=[v["id"]])
    a = client.post(f"{URL}/{v['id']}/zahlung?status=offen")
    assert a.status_code == 409 and "stornieren" in a.json()["detail"]
