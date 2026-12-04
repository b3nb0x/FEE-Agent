"""Zusammenhänge im Fall: gemeinsame Begriffe der Dokumente mit Fundstelle. Alle Daten erfunden."""
from feeagent import agent, graph


def _texte(ordner):
    d = ordner / "dokumente"
    d.mkdir(parents=True, exist_ok=True)
    (d / "kuendigung.txt").write_text(
        "Die Beispiel GmbH kündigt Herrn Max Mustermann fristlos nach § 626 BGB zum 01.03.2026.", encoding="utf-8")
    (d / "klage.txt").write_text(
        "Klage, Az. 12 O 345/25: Die Kündigung nach §626 BGB ist unwirksam. Streitwert 4.500,00 EUR.\n"
        "Kläger: max mustermann", encoding="utf-8")


def test_graph_verbindet_dokumente_ueber_begriffe_und_zeigt_die_stelle(tmp_path):
    _texte(tmp_path)
    g = graph.build(tmp_path, ["Max Mustermann", "Xy"])
    norm = [k for k in g["edges"] if k["nach"] == "Norm:§ 626 BGB"]
    assert {k["von"] for k in norm} == {"kuendigung", "klage"}  # auch ohne Leerzeichen geschrieben
    assert any("fristlos nach § 626 BGB zum" in k["stelle"] for k in norm)
    assert {k["von"] for k in g["edges"] if k["nach"] == "Beteiligte:Max Mustermann"} == {"kuendigung", "klage"}
    assert g["nodes"]["beteiligte"] == ["Max Mustermann"]  # zu kurze Namen werden nicht gesucht
    assert any(k["nach"] == "Az:12 O 345/25" and k["von"] == "klage" for k in g["edges"])
    assert any(k["nach"] == "Betrag:4.500,00 €" for k in g["edges"])
    assert graph.build(tmp_path)["nodes"]["beteiligte"] == []
    assert g["nodes"]["normen"] == ["§ 626 BGB"]


def test_namen_nur_als_ganzes_wort_auch_ueber_zeilen_und_mit_sonderzeichen(tmp_path):
    d = tmp_path / "dokumente"
    d.mkdir()
    (d / "a.txt").write_text("Die langfristige Planung der A+B Co. (Berlin) betrifft Erika\nMusterfrau.", encoding="utf-8")
    g = graph.build(tmp_path, ["Lang", " Erika  Musterfrau ", "A+B Co. (Berlin)"])
    assert g["nodes"]["beteiligte"] == ["A+B Co. (Berlin)", "Erika Musterfrau"]


def test_tabelle_mit_tausenden_betraegen_bleibt_begrenzt(tmp_path):
    d = tmp_path / "dokumente"
    d.mkdir()
    (d / "liste.csv").write_text("\n".join(f"{i},00 EUR" for i in range(5000)), encoding="utf-8")
    assert len(graph.build(tmp_path)["edges"]) == 200


def test_schnittstelle_nimmt_die_kontakte_des_falls_und_trennt_die_faelle(client):
    for slug in ("za", "zb"):
        assert client.post("/api/mandates", json={"slug": slug, "anzeigename": slug}).status_code == 200
    _texte(agent.mandate_path("za"))
    assert client.post("/api/mandates/za/kontakte", json={"rolle": "mandant", "name": "Max Mustermann"}).status_code == 200
    g = client.get("/api/mandates/za/graph").json()
    assert g["nodes"]["beteiligte"] == ["Max Mustermann"] and len(g["nodes"]["dokumente"]) == 2
    (agent.mandate_path("zb") / "dokumente").mkdir(parents=True, exist_ok=True)
    (agent.mandate_path("zb") / "dokumente" / "brief.txt").write_text("Max Mustermann und § 626 BGB", encoding="utf-8")
    zb = client.get("/api/mandates/zb/graph").json()  # anderer Fall: eigene Dokumente, fremde Kontakte nicht
    assert zb["nodes"]["dokumente"] == ["brief"] and zb["nodes"]["beteiligte"] == []
    from feeagent import db
    assert [e["aktion"] for e in db.audit_liste("za")].count("zusammenhaenge-abruf") == 1
