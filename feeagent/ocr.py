"""F.E.E. Agent – OCR-/Dokumentenverarbeitung (Skill 16 als Code)."""
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import paperless, xmlpruefung


def _run(cmd: list) -> tuple:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        return r.returncode, r.stdout, r.stderr
    except FileNotFoundError:
        return 127, "", "Werkzeug nicht installiert: " + cmd[0]


def ocr_pdf(pdf: Path, out_txt: Path) -> str:
    """PDF → Text. Erst Text-Layer (pdftotext), sonst OCR (pdftoppm + tesseract)."""
    rc, _, err = _run(["pdftotext", "-layout", str(pdf), str(out_txt)])
    if rc == 0 and out_txt.exists() and out_txt.stat().st_size > 50:
        return "pdftotext (Text-Layer)"
    out_txt.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix="fee_ocr_") as tmp:
        rc, _, err = _run(["pdftoppm", "-r", "300", "-png", str(pdf), str(Path(tmp) / "s")])
        if rc != 0:
            raise RuntimeError(f"pdftoppm fehlgeschlagen: {err}")
        pages = sorted(Path(tmp).glob("*.png"))
        texts = []
        for nr, page in enumerate(pages, start=1):
            rc, text, err = _run(["tesseract", str(page), "stdout", "-l", "deu"])
            if rc != 0:  # fehlende Seite = womöglich fehlende Frist
                raise RuntimeError(f"tesseract fehlgeschlagen (Seite {nr}): {err}")
            texts.append(text)
    out_txt.write_text("\n\n".join(texts), encoding="utf-8")
    return f"OCR (tesseract, {len(pages)} Seiten)"


def ocr_image(img: Path, out_txt: Path) -> str:
    rc, text, err = _run(["tesseract", str(img), "stdout", "-l", "deu"])
    if rc != 0:
        raise RuntimeError("tesseract fehlgeschlagen: " + err)
    out_txt.write_text(text, encoding="utf-8")
    return "OCR (tesseract)"


def _text_lesen(src: Path) -> str:
    daten = src.read_bytes()
    try:
        return daten.decode("utf-8-sig")
    except UnicodeDecodeError:
        return daten.decode("cp1252", errors="replace")


def _html_text(html: str) -> str:
    import re
    from html import unescape
    html = re.sub(r"(?is)<(script|style)\b.*?</\1\s*>", "", html)
    html = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h\d)\s*>", "\n", html)
    return unescape(re.sub(r"<[^>]+>", " ", html)).replace("\xa0", " ")


def _ablegen(eingang: Path, name: str, daten: bytes) -> Path:
    """Original ablegen, ohne je eine andere Datei (oder deren Volltext) zu
    überschreiben. Identische Datei wird wiederverwendet."""
    name = Path(name).name
    stamm, endung = Path(name).stem, Path(name).suffix
    i = 0
    while True:
        dst = eingang / (f"{stamm}_{i}{endung}" if i else name)
        if dst.exists() and dst.read_bytes() == daten:
            return dst
        # Volltext heißt <stamm>.txt/.csv – der Stamm muss deshalb frei sein
        if not any(p.stem == dst.stem for p in eingang.iterdir()):
            dst.write_bytes(daten)
            return dst
        i += 1


def convert_office(doc: Path, outdir: Path) -> Path:
    """DOC(X)/ODT/RTF/XLS(X)/ODS → txt/csv per LibreOffice headless."""
    r = subprocess.run(
        ["libreoffice", "--headless", "--convert-to",
         "csv" if doc.suffix.lower() in (".xlsx", ".xls", ".ods") else "txt:Text",
         "--outdir", str(outdir), str(doc)],
        capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        raise RuntimeError("libreoffice fehlgeschlagen: " + r.stderr)
    produced = outdir / (doc.stem + (".csv" if doc.suffix.lower() in
                                     (".xlsx", ".xls", ".ods") else ".txt"))
    if not produced.exists():
        raise RuntimeError("Konvertierung erzeugte keine Datei")
    return produced


def _email_import(src: Path, out_txt: Path) -> None:
    """E-Mail (.eml) → Text: Kopf (Von/An/Datum/Betreff) + Body."""
    import email
    from email import policy
    msg = email.message_from_bytes(src.read_bytes(), policy=policy.default)
    kopf = (f"Von: {msg.get('From','')}\nAn: {msg.get('To','')}\n"
            f"Datum: {msg.get('Date','')}\nBetreff: {msg.get('Subject','')}\n\n")
    body = ""
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is not None:
        body = part.get_content()
        if part.get_content_type() == "text/html":
            body = _html_text(body)
    # verschachtelte E-Mails: Body kann base64-kodiert ankommen → dekodieren
    import base64
    b = body.strip()
    if b and "\n" in b and not b.startswith(("Von:", "An:")):
        try:
            dekodiert = base64.b64decode("".join(b.split()), validate=True).decode("utf-8")
            if sum(c.isprintable() or c in "\n\r\t" for c in dekodiert) / max(len(dekodiert), 1) > 0.9:
                body = dekodiert
                if body.startswith(("Subject:", "From:")):
                    # dekodiert = komplette innere E-Mail → sauber neu parsen
                    inner_msg = email.message_from_string(body, policy=policy.default)
                    kopf = (f"Von: {inner_msg.get('From','')}\nAn: {inner_msg.get('To','')}\n"
                            f"Datum: {inner_msg.get('Date','')}"
                            f"\nBetreff: {inner_msg.get('Subject','')}\n\n")
                    body = (inner_msg.get_body(preferencelist=("plain",)).get_content()
                            if not inner_msg.is_multipart() else body)
        except Exception:  # noqa: BLE001 – dann war es echter Text
            pass
    out_txt.write_text(kopf + body, encoding="utf-8")


def _email_anhaenge(src: Path, eingang: Path) -> list:
    """Anhänge aus .eml extrahieren (Originale nach eingang/)."""
    import email
    from email import policy
    msg = email.message_from_bytes(src.read_bytes(), policy=policy.default)
    out = []
    for part in msg.walk():
        fn = part.get_filename()
        daten = part.get_payload(decode=True)
        if not fn:
            continue
        if not daten and part.get_content_type() == "message/rfc822":
            # verschachtelte E-Mail: Payload ist das innere Message-Objekt
            inner = part.get_payload()
            daten = (inner[0] if isinstance(inner, list) else inner).as_bytes()
        if not daten:
            continue
        out.append(_ablegen(eingang, fn, daten))
    return out


def process_document(src: Path, mandate_dir: Path) -> dict:
    """Nimmt ein Dokument ins Mandat auf: Original → eingang/, Volltext → dokumente/."""
    eingang = mandate_dir / "eingang"
    dokumente = mandate_dir / "dokumente"
    eingang.mkdir(exist_ok=True), dokumente.mkdir(exist_ok=True)
    dst = src if src.parent == eingang else _ablegen(eingang, src.name, src.read_bytes())
    src = dst  # ab hier nur noch mit der abgelegten Kopie arbeiten
    paperless.vormerken(src.name, mandate_dir)  # auch wenn der Text unten nicht lesbar ist

    out_txt = dokumente / (src.stem + ".txt")
    suffix = src.suffix.lower()
    methode = hinweis = ""
    anhaenge: list = []
    try:
        if suffix == ".pdf":
            methode = ocr_pdf(src, out_txt)
        elif suffix in (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp"):
            methode = ocr_image(src, out_txt)
        elif suffix in (".doc", ".docx", ".odt", ".rtf"):
            methode = "LibreOffice"
            produced = convert_office(src, dokumente)
            if produced != out_txt:
                shutil.move(str(produced), str(out_txt))
        elif suffix == ".txt":
            methode = "Text"
            out_txt.write_text(_text_lesen(src), encoding="utf-8")
        elif suffix == ".xml":
            methode = "XML"
            try:
                out_txt.write_text(xmlpruefung.text(src.read_bytes()), encoding="utf-8")
            except xmlpruefung.XmlFehler as e:
                hinweis = (f"Das Original ist gespeichert, aber ohne lesbaren Text. {e}. "
                           "Bitte Inhalt und Fristen selbst prüfen.")
        elif suffix in (".eml",):
            methode = "E-Mail (.eml)"
            _email_import(src, out_txt)
            anhaenge = _email_anhaenge(src, eingang)
        elif suffix in (".xls", ".xlsx", ".ods"):
            methode = "LibreOffice (csv)"
            convert_office(src, dokumente)  # bleibt als .csv
            out_txt = dokumente / (src.stem + ".csv")
        else:
            return {"ok": False, "fehler": f"Nicht unterstützter Typ: {suffix}",
                    "dateien": [dst.name]}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "fehler": str(e), "original": dst.name, "dateien": [dst.name]}

    volltext = ""
    if out_txt.exists():
        volltext = out_txt.read_text(encoding="utf-8", errors="replace")[:200000]

    # Anhänge automatisch durch dieselbe Pipeline (Original → eingang/, Text → dokumente/)
    ergebnisse = [process_document(a, mandate_dir) for a in anhaenge]
    ok_anh = [r for r in ergebnisse if r.get("ok")]

    # Nur Namen: Die Antwort geht an den Browser, Serverpfade gehören dort nicht hin
    return {"ok": True, "original": dst.name, "volltext_datei": out_txt.name,
            # alle abgelegten Originale, auch Anhänge, die nicht lesbar waren
            "dateien": [dst.name, *(d for r in ergebnisse for d in r["dateien"])],
            "hinweis": hinweis,
            "methode": methode + (f" ({len(ok_anh)} Anhang/Anhänge verarbeitet)"
                                  if ok_anh else ""),
            "volltext": volltext,
            "anhaenge": [{"datei": r["original"], "methode": r["methode"]}
                         for r in ok_anh],
            "anhaenge_fehler": [r["hinweis"] if r["ok"] else r["fehler"] for r in ergebnisse
                                if not r["ok"] or r["hinweis"]]}
