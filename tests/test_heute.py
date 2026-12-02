"""Startseite „Heute“: nur lesen, nur aktive Fälle, nur angemeldet. Alle Daten erfunden."""
import io
from datetime import date, timedelta

from conftest import konto, stammdaten


def _tag(n: int) -> str:
    return (date.today() + timedelta(days=n)).isoformat()


def test_heute_sammelt_nur_aktive_faelle(client):
    for slug, name in (("aktiv", "Muster ./. Beispiel"), ("alt", "Archiv ./. Fall")):
        assert client.post("/api/mandates", json={"slug": slug, "anzeigename": name}).status_code == 200
        for n, text in ((-2, "Überfällig"), (3, "auto: Klagefrist"), (30, "Später")):
            assert client.post(f"/api/mandates/{slug}/fristen", json={"datum": _tag(n), "text": text}).status_code == 200
        client.post(f"/api/mandates/{slug}/documents",
                    files={"file": ("brief.txt", io.BytesIO(b"Erfundener Brief"), "text/plain")})
    stammdaten(client, "aktiv")
    client.post("/api/mandates/aktiv/zeiten", json={"datum": _tag(0), "minuten": 30, "text": "Beratung"})
    client.post("/api/mandates/aktiv/zeiten/abrechnen")
    assert client.post("/api/mandates/aktiv/rechnungen", json={"zeiten": True, "stundensatz": "100"}).status_code == 200
    assert client.delete("/api/mandates/alt?trotzdem=true").status_code == 200

    h = client.get("/api/heute").json()
    assert {f["mandate"] for f in h["fristen"]} == {"aktiv"}
    assert [f["text"] for f in h["fristen"]] == ["Überfällig", "auto: Klagefrist"]  # 30 Tage fehlen
    assert h["fristen"][0]["ueberfaellig"] and h["fristen"][0]["anzeigename"] == "Muster ./. Beispiel"
    assert h["ungeprueft"] == 1
    assert h["dateien_neu"] == 1
    assert [(r["mandate"], r["brutto"] > 0) for r in h["rechnungen"]] == [("aktiv", True)]
    assert [f["slug"] for f in h["zuletzt"]] == ["aktiv"]

    # Bezahlte und stornierte Rechnungen sind nicht offen
    rid = client.get("/api/mandates/aktiv/rechnungen").json()[0]["id"]
    assert client.post(f"/api/mandates/aktiv/rechnungen/{rid}/zahlung?status=bezahlt").status_code == 200
    assert client.get("/api/heute").json()["rechnungen"] == []


def test_heute_rechte(test_env, client):
    assert client.post("/api/mandates", json={"slug": "f", "anzeigename": "F"}).status_code == 200
    konto("nutzerin")
    test_env.post("/api/logout")
    assert test_env.get("/api/heute").status_code == 401
    test_env.post("/api/login", json={"username": "nutzerin", "password": "test"})
    assert test_env.get("/api/heute").status_code == 200  # wie /api/mandates und /api/fristen
    assert test_env.post("/api/heute").status_code == 405  # nur lesen
