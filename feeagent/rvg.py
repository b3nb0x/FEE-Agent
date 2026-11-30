"""FEE-Agent rvg – Wertgebühren nach § 13 RVG.

Stand: KostBRÄG 2025 (BGBl. 2025 I Nr. 109, Anlage 2). Für Altaufträge gilt
ggf. die frühere Tabelle (§ 60 RVG). Keine Rechtsberatung.
"""
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

# § 13 Abs. 1 RVG: (bis Wert, je angefangene weitere €, Erhöhung in €)
STUFEN = [
    (2_000, 500, "41.50"), (10_000, 1_000, "59.50"), (25_000, 3_000, "55"),
    (50_000, 5_000, "86"), (200_000, 15_000, "99.50"), (500_000, 30_000, "140"),
    (None, 50_000, "175"),
]
MAX_WERT = 30_000_000  # § 22 Abs. 2 RVG (bei mehreren Auftraggebern ggf. höher)


def _cent(d: Decimal) -> Decimal:
    return d.quantize(Decimal("0.01"), ROUND_HALF_UP)  # § 2 Abs. 2 RVG


def gebuehr(streitwert: float, satz: float) -> dict | None:
    """Gebühr in EUR für Gegenstandswert und Gebührensatz."""
    if not (0 < streitwert <= MAX_WERT and 0 < satz <= 10):
        return None
    wert, stufe, unten = Decimal(str(streitwert)), Decimal("51.50"), 500
    for grenze, schritt, plus in STUFEN:
        if wert <= unten:
            break
        teil = (min(wert, Decimal(grenze)) if grenze else wert) - unten
        stufe += (teil / schritt).to_integral_value(ROUND_CEILING) * Decimal(plus)
        unten = grenze or wert
    betrag = max(_cent(stufe * Decimal(str(satz))), Decimal(15))  # § 13 Abs. 3
    return {"stufe": float(stufe), "satz": satz, "betrag": float(betrag),
            "betrag_inkl_ust": float(_cent(betrag * Decimal("1.19")))}
