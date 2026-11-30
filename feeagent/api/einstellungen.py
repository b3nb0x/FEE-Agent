"""KI-Endpoint und Kanzleidaten."""
import json
import urllib.request
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .. import agent, db, netconfig
from .gemeinsam import (
    endpoint_pruefen,
    load_config,
    nutzer,
    require_admin,
    sauber,
    save_config,
    stundensatz_lesen,
)

router = APIRouter()


class Settings(BaseModel):
    endpoint: str
    model: str
    api_key: str = ""
    stundensatz: str = ""   # €/h für Rechnungen


@router.get("/api/settings")
def get_settings(request: Request):
    cfg = load_config()
    # Feste Liste: künftige geheime Einstellungen dürfen hier nicht erscheinen
    return {"endpoint": cfg["endpoint"], "model": cfg["model"],
            "stundensatz": cfg.get("stundensatz", ""),
            "extern": netconfig.endpoint_extern(cfg["endpoint"]),
            "api_key": cfg["api_key"] if request.state.user["role"] == "admin" else ""}


@router.post("/api/test")
def test_verbindung(request: Request, s: Settings):
    """Mini-Chat an den Endpoint – zeigt sofort, ob Token/Modell stimmen."""
    require_admin(request)
    endpoint_pruefen(s.endpoint)
    try:
        antwort = agent.llm_chat(s.endpoint, s.model or "test",
                                 "Du bist ein Verbindungstest.",
                                 "Antworte nur mit: ok", s.api_key, timeout=30)
        return {"ok": True, "antwort": antwort.strip()[:60]}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "fehler": str(e)[:200]}


@router.post("/api/models")
def list_models(request: Request, s: Settings):
    """Modelle eines OpenAI-kompatiblen Endpoints für die Dropdown-Auswahl."""
    require_admin(request)
    endpoint_pruefen(s.endpoint)
    url = s.endpoint.rstrip("/") + "/models"
    headers = {}
    if s.api_key:
        headers["Authorization"] = f"Bearer {s.api_key}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with netconfig.http_oeffnen(req, timeout=10) as r:
            data = json.loads(r.read().decode())
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"Endpoint nicht erreichbar: {e}")
    modelle = [m.get("id", "") for m in data.get("data", []) if m.get("id")]
    if not modelle:
        raise HTTPException(502, "Endpoint lieferte keine Modelle")
    return modelle


@router.post("/api/settings")
def set_settings(s: Settings, request: Request):
    require_admin(request)
    endpoint_pruefen(s.endpoint)
    stundensatz_lesen(s.stundensatz)
    save_config(s.model_dump())
    db.audit(nutzer(request), "einstellungen", "", urlsplit(s.endpoint).hostname)
    return {"ok": True}


class Kanzlei(BaseModel):
    name: str = Field("", max_length=200)
    strasse: str = Field("", max_length=200)
    plz: str = Field("", max_length=10)
    ort: str = Field("", max_length=100)
    ansprechpartner: str = Field("", max_length=100)
    telefon: str = Field("", max_length=50)
    email: str = Field("", max_length=200)
    iban: str = Field("", max_length=40)
    steuernummer: str = Field("", max_length=30)
    ust_id: str = Field("", max_length=20)
    steuer: Literal["", "19", "klein"] = ""
    zahlungsziel: int = Field(14, ge=0, le=365)


@router.get("/api/kanzlei")
def kanzlei_lesen(request: Request):
    require_admin(request)
    return Kanzlei(**db.kanzlei())


@router.put("/api/kanzlei")
def kanzlei_speichern(k: Kanzlei, request: Request):
    require_admin(request)
    d = sauber(k)
    d["iban"] = d["iban"].replace(" ", "").upper()
    d["ust_id"] = d["ust_id"].replace(" ", "").upper()
    db.kanzlei_set(d)
    db.audit(nutzer(request), "kanzleidaten")
    return {"ok": True}
