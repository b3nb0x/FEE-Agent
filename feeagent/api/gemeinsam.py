"""Gemeinsame Prüfungen und Zugriffe der Schnittstellen."""
from datetime import date
from pathlib import Path

from fastapi import HTTPException
from pydantic import BaseModel

from .. import agent, db, netconfig

DEFAULT_CONFIG = {
    "endpoint": "http://localhost:8080/v1",
    "model": "local-model",
    "api_key": "",
}


def require_admin(request) -> dict:
    s = getattr(request.state, "user", None)
    if not s or s["role"] != "admin":
        raise HTTPException(403, "Admin-Rechte erforderlich")
    return s


def datum_ok(s: str) -> bool:
    """Echtes Kalenderdatum im Format JJJJ-MM-TT (31.02. wird abgelehnt)."""
    try:
        return date.fromisoformat(s).isoformat() == s
    except ValueError:
        return False


def endpoint_pruefen(url: str) -> None:
    if not netconfig.endpoint_gueltig(url):
        raise HTTPException(400, "Endpoint muss mit http:// oder https:// beginnen")


def stundensatz_lesen(wert) -> float:
    """Stundensatz lesen (auch "120,50"); 0 = nicht gesetzt."""
    try:
        satz = float(str(wert or 0).replace(",", "."))
    except ValueError:
        satz = -1
    if not 0 <= satz <= 10_000:
        raise HTTPException(400, "Stundensatz ungültig (z. B. 120,50)")
    return satz


def load_config() -> dict:
    return db.get_settings(DEFAULT_CONFIG)


def save_config(cfg: dict) -> None:
    db.set_settings(cfg)


def nutzer(request) -> str:
    return getattr(getattr(request, "state", None), "user", {}).get("user", "?")


def sauber(m: BaseModel) -> dict:
    """Leerraum vereinheitlichen; Steuerzeichen wären ungültiges XML."""
    return {k: " ".join("".join(z if z.isprintable() else " " for z in v).split())
            if isinstance(v, str) else v for k, v in m.model_dump().items()}


def fall_ordner(slug: str) -> Path:
    p = agent.mandate_path(slug)
    if not p.exists():
        raise HTTPException(404, "Mandat nicht gefunden")
    return p


def originale(p: Path) -> dict:
    """Name → Datei. Zugriff nur über diese Liste, nie über einen Pfad vom Client."""
    return {f.name: f for f in (p / "eingang").glob("*")
            if f.is_file() and not f.is_symlink()}


def volltext_datei(p: Path, original: Path) -> Path | None:
    return next((t for e in (".txt", ".csv")
                 if (t := p / "dokumente" / (original.stem + e)).is_file()), None)
