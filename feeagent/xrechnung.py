"""FEE-Agent xrechnung – Rechnungsdaten und XRechnung 3.0 (CII, EN 16931).

shortcut: nur deutsche Kanzlei und deutsche Empfänger, nur Zeithonorar, 19 %
USt oder Kleinunternehmer (§ 19 UStG). Ausland, Reverse Charge, Auslagen,
Vorschüsse, Storno und andere Steuersätze erst nach steuerlicher Klärung.
Noch NICHT mit dem KoSIT-Validator geprüft: Export bleibt als ungeprüft
gekennzeichnet, bis Beispielrechnungen alle Regeln bestehen. Die steuerliche
Richtigkeit prüft auch der Validator nicht.
"""
import re
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from xml.sax.saxutils import escape

KANZLEI = {"name": "Kanzleiname", "strasse": "Straße", "plz": "PLZ", "ort": "Ort",
           "ansprechpartner": "Ansprechpartner", "telefon": "Telefon",
           "email": "E-Mail", "iban": "IBAN"}
EMPFAENGER = {"name": "Name", "strasse": "Straße", "plz": "PLZ", "ort": "Ort"}
KLEIN = "Steuerfrei nach § 19 UStG (Kleinunternehmer)"


def _cent(d: Decimal) -> Decimal:
    return d.quantize(Decimal("0.01"), ROUND_HALF_UP)


def _iban_ok(iban: str) -> bool:
    if not re.fullmatch(r"DE[0-9]{20}", iban):
        return False
    return int(iban[4:] + "1314" + iban[2:4]) % 97 == 1  # D=13, E=14


def fehler(kanzlei: dict, empfaenger: dict) -> list:
    """Fehlende oder ungültige Pflichtangaben (§ 14 Abs. 4 UStG, XRechnung)."""
    out = [f"Kanzlei: {t} fehlt" for k, t in KANZLEI.items() if not kanzlei.get(k)]
    out += [f"Empfänger: {t} fehlt" for k, t in EMPFAENGER.items() if not empfaenger.get(k)]
    if not (kanzlei.get("steuernummer") or kanzlei.get("ust_id")):
        out.append("Kanzlei: Steuernummer oder USt-IdNr. fehlt")
    if kanzlei.get("ust_id") and not re.fullmatch(r"DE[0-9]{9}", kanzlei["ust_id"]):
        out.append("Kanzlei: USt-IdNr. ungültig (DE und 9 Ziffern)")
    if kanzlei.get("iban") and not _iban_ok(kanzlei["iban"]):
        out.append("Kanzlei: IBAN ungültig (nur deutsche IBAN)")
    if kanzlei.get("telefon") and len(re.findall(r"[0-9]", kanzlei["telefon"])) < 3:
        out.append("Kanzlei: Telefonnummer ungültig")
    if kanzlei.get("steuer") not in ("19", "klein"):
        out.append("Kanzlei: Umsatzsteuer auswählen")
    for wer, d in (("Kanzlei", kanzlei), ("Empfänger", empfaenger)):
        if d.get("plz") and not re.fullmatch(r"[0-9]{5}", d["plz"]):
            out.append(f"{wer}: PLZ ungültig")
        if d.get("email") and not re.fullmatch(r"[^@\s]+@[^@\s.]+([.][^@\s.]+)+", d["email"]):
            out.append(f"{wer}: E-Mail ungültig")
    return out


def berechnen(kanzlei: dict, empfaenger: dict, zeiten: list, satz: float,
              heute: date) -> dict:
    """Unveränderliche Rechnungsdaten. Summe = Summe der gerundeten Positionen."""
    preis = Decimal(str(satz))
    positionen = [{**z, "betrag": float(_cent(preis * z["minuten"] / 60))} for z in zeiten]
    netto = sum((Decimal(str(p["betrag"])) for p in positionen), Decimal(0))
    ust = _cent(netto * Decimal("0.19")) if kanzlei["steuer"] == "19" else Decimal(0)
    tage = sorted(z["datum"] for z in zeiten)
    return {"kanzlei": kanzlei, "empfaenger": empfaenger, "positionen": positionen,
            "netto": float(netto), "ust": float(ust), "brutto": float(netto + ust),
            "von": tage[0], "bis": tage[-1],
            "faellig": (heute + timedelta(days=int(kanzlei["zahlungsziel"]))).isoformat()}


def _e(tag: str, inhalt, attr: str = "") -> str:
    return f"<ram:{tag}{attr}>{escape(str(inhalt))}</ram:{tag}>"


def _tag(d: str) -> str:
    return f'<udt:DateTimeString format="102">{d.replace("-", "")}</udt:DateTimeString>'


def _adresse(d: dict) -> str:
    return ("<ram:PostalTradeAddress>" + _e("PostcodeCode", d["plz"])
            + _e("LineOne", d["strasse"]) + _e("CityName", d["ort"])
            + _e("CountryID", "DE") + "</ram:PostalTradeAddress>"
            "<ram:URIUniversalCommunication>"
            + _e("URIID", d["email"], ' schemeID="EM"') + "</ram:URIUniversalCommunication>")


def xml(r: dict) -> str:
    """XRechnung 3.0 aus einer gespeicherten Rechnung (mit r["daten"])."""
    d = r["daten"]
    k, e = d["kanzlei"], d["empfaenger"]
    regel = k["steuer"] == "19"
    kat, prozent = ("S", "19") if regel else ("E", "0")
    steuerart = _e("CategoryCode", kat) + _e("RateApplicablePercent", prozent)
    zeilen = "".join(
        "<ram:IncludedSupplyChainTradeLineItem>"
        f"<ram:AssociatedDocumentLineDocument>{_e('LineID', i)}</ram:AssociatedDocumentLineDocument>"
        f"<ram:SpecifiedTradeProduct>{_e('Name', p['datum'] + ': ' + p['text'])}</ram:SpecifiedTradeProduct>"
        "<ram:SpecifiedLineTradeAgreement><ram:NetPriceProductTradePrice>"
        # Preis je 60 Minuten: exakt, anders als z. B. 0,1667 Stunden
        + _e("ChargeAmount", r["stundensatz"]) + _e("BasisQuantity", 60, ' unitCode="MIN"')
        + "</ram:NetPriceProductTradePrice></ram:SpecifiedLineTradeAgreement>"
        f"<ram:SpecifiedLineTradeDelivery>{_e('BilledQuantity', p['minuten'], ' unitCode=' + chr(34) + 'MIN' + chr(34))}"
        "</ram:SpecifiedLineTradeDelivery><ram:SpecifiedLineTradeSettlement>"
        f"<ram:ApplicableTradeTax>{_e('TypeCode', 'VAT')}{steuerart}</ram:ApplicableTradeTax>"
        "<ram:SpecifiedTradeSettlementLineMonetarySummation>"
        + _e("LineTotalAmount", f"{p['betrag']:.2f}")
        + "</ram:SpecifiedTradeSettlementLineMonetarySummation>"
        "</ram:SpecifiedLineTradeSettlement></ram:IncludedSupplyChainTradeLineItem>"
        for i, p in enumerate(d["positionen"], start=1))
    register = "".join(
        f"<ram:SpecifiedTaxRegistration>{_e('ID', k[f], f' schemeID={chr(34)}{s}{chr(34)}')}"
        "</ram:SpecifiedTaxRegistration>"
        for f, s in (("steuernummer", "FC"), ("ust_id", "VA")) if k.get(f))
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rsm:CrossIndustryInvoice'
        ' xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"'
        ' xmlns:ram="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"'
        ' xmlns:udt="urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100">'
        "<rsm:ExchangedDocumentContext><ram:BusinessProcessSpecifiedDocumentContextParameter>"
        + _e("ID", "urn:fdc:peppol.eu:2017:poacc:billing:01:1.0")
        + "</ram:BusinessProcessSpecifiedDocumentContextParameter>"
        "<ram:GuidelineSpecifiedDocumentContextParameter>"
        + _e("ID", "urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0")
        + "</ram:GuidelineSpecifiedDocumentContextParameter></rsm:ExchangedDocumentContext>"
        f"<rsm:ExchangedDocument>{_e('ID', r['nummer'])}{_e('TypeCode', 380)}"
        f"<ram:IssueDateTime>{_tag(r['datum'])}</ram:IssueDateTime></rsm:ExchangedDocument>"
        f"<rsm:SupplyChainTradeTransaction>{zeilen}<ram:ApplicableHeaderTradeAgreement>"
        + _e("BuyerReference", e.get("referenz") or r["nummer"])
        + f"<ram:SellerTradeParty>{_e('Name', k['name'])}<ram:DefinedTradeContact>"
        + _e("PersonName", k["ansprechpartner"])
        + f"<ram:TelephoneUniversalCommunication>{_e('CompleteNumber', k['telefon'])}"
        "</ram:TelephoneUniversalCommunication>"
        f"<ram:EmailURIUniversalCommunication>{_e('URIID', k['email'])}"
        "</ram:EmailURIUniversalCommunication></ram:DefinedTradeContact>"
        f"{_adresse(k)}{register}</ram:SellerTradeParty>"
        f"<ram:BuyerTradeParty>{_e('Name', e['name'])}{_adresse(e)}</ram:BuyerTradeParty>"
        "</ram:ApplicableHeaderTradeAgreement><ram:ApplicableHeaderTradeDelivery/>"
        "<ram:ApplicableHeaderTradeSettlement>"
        + _e("PaymentReference", r["nummer"]) + _e("InvoiceCurrencyCode", "EUR")
        + f"<ram:SpecifiedTradeSettlementPaymentMeans>{_e('TypeCode', 58)}"
        f"<ram:PayeePartyCreditorFinancialAccount>{_e('IBANID', k['iban'])}"
        "</ram:PayeePartyCreditorFinancialAccount></ram:SpecifiedTradeSettlementPaymentMeans>"
        "<ram:ApplicableTradeTax>" + _e("CalculatedAmount", f"{d['ust']:.2f}")
        + _e("TypeCode", "VAT") + ("" if regel else _e("ExemptionReason", KLEIN))
        + _e("BasisAmount", f"{d['netto']:.2f}") + steuerart + "</ram:ApplicableTradeTax>"
        f"<ram:BillingSpecifiedPeriod><ram:StartDateTime>{_tag(d['von'])}</ram:StartDateTime>"
        f"<ram:EndDateTime>{_tag(d['bis'])}</ram:EndDateTime></ram:BillingSpecifiedPeriod>"
        f"<ram:SpecifiedTradePaymentTerms><ram:DueDateDateTime>{_tag(d['faellig'])}"
        "</ram:DueDateDateTime></ram:SpecifiedTradePaymentTerms>"
        "<ram:SpecifiedTradeSettlementHeaderMonetarySummation>"
        + _e("LineTotalAmount", f"{d['netto']:.2f}")
        + _e("TaxBasisTotalAmount", f"{d['netto']:.2f}")
        + _e("TaxTotalAmount", f"{d['ust']:.2f}", ' currencyID="EUR"')
        + _e("GrandTotalAmount", f"{d['brutto']:.2f}")
        + _e("DuePayableAmount", f"{d['brutto']:.2f}")
        + "</ram:SpecifiedTradeSettlementHeaderMonetarySummation>"
        "</ram:ApplicableHeaderTradeSettlement></rsm:SupplyChainTradeTransaction>"
        "</rsm:CrossIndustryInvoice>")
