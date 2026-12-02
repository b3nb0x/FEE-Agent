"""KI-Ziele (lokal und cloud) und Kanzleidaten."""
import json
import os
import urllib.request
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .. import agent, analysen, db, feiertage, freigabe, netconfig
from .gemeinsam import (
    load_config,
    nutzer,
    require_admin,
    sauber,
    stundensatz_lesen,
)

router = APIRouter()


class Settings(BaseModel):
    endpoint: str = Field(max_length=500)  # lokales Ziel, darf leer sein
    model: str = Field(max_length=200)
    api_key: str = Field("", max_length=4000)
    # Pflicht: Ein alter offener Tab bekommt 422 und überschreibt nichts
    cloud_endpoint: str = Field(max_length=500)
    cloud_model: str = Field(max_length=200)
    cloud_api_key: str = Field(max_length=4000)
    stundensatz: str = ""   # €/h für Rechnungen


class Pruefziel(BaseModel):
    """Eingaben eines Bereichs, noch nicht gespeichert."""
    slot: Literal["lokal", "cloud"]
    endpoint: str = Field(max_length=500)
    model: str = Field("", max_length=200)
    api_key: str = Field("", max_length=4000)

    def ziel(self) -> dict:
        z = {"art": self.slot, "endpoint": self.endpoint.strip(),
             "model": self.model.strip() or "test", "api_key": self.api_key.strip()}
        if grund := freigabe.fehler(z) or \
                freigabe.schluessel_fehler(z, [*db.ki_ziele().values()]):
            raise HTTPException(400, grund)
        return z


@router.get("/api/settings")
def get_settings(request: Request):
    cfg = load_config()
    ziele = freigabe.ziele(cfg)
    lokal, cloud = ziele["lokal"], ziele["cloud"]
    admin = request.state.user["role"] == "admin"
    # Feste Liste: künftige geheime Einstellungen dürfen hier nicht erscheinen
    return {"endpoint": lokal["endpoint"], "model": lokal["model"],
            "api_key": lokal["api_key"] if admin else "",
            "cloud_endpoint": cloud["endpoint"], "cloud_model": cloud["model"],
            "cloud_api_key": cloud["api_key"] if admin else "",
            "stundensatz": cfg.get("stundensatz", ""),
            # Vorlage für das lokale Ziel, nur wenn es den Dienst im selben Gerät gibt
            **({"ki_im_geraet": {"endpoint": url, "model": os.environ.get("FEE_KI_LOKAL_MODELL", "")}}
               if (url := os.environ.get("FEE_KI_LOKAL_URL")) else {})}


@router.post("/api/test")
def test_verbindung(request: Request, p: Pruefziel):
    """Mini-Chat ohne Falldaten – zeigt sofort, ob Token/Modell stimmen."""
    require_admin(request)
    z = p.ziel()
    try:
        antwort = agent.llm_chat(z["endpoint"], z["model"],
                                 "Du bist ein Verbindungstest.",
                                 "Antworte nur mit: ok", z["api_key"], timeout=30)
        return {"ok": True, "antwort": antwort.strip()[:60]}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "fehler": str(e)[:200]}


@router.post("/api/models")
def list_models(request: Request, p: Pruefziel):
    """Modelle eines OpenAI-kompatiblen Endpoints für die Dropdown-Auswahl."""
    require_admin(request)
    z = p.ziel()
    url = z["endpoint"].rstrip("/") + "/models"
    headers = {}
    if z["api_key"]:
        headers["Authorization"] = f"Bearer {z['api_key']}"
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
    stundensatz_lesen(s.stundensatz)
    try:
        with analysen.fall_sperre:
            widerrufen = db.ki_einstellungen_speichern(s.model_dump(), nutzer(request))
    except freigabe.Gesperrt as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "widerrufen": widerrufen}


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
    bundesland: Literal[("", *feiertage.LAENDER)] = ""  # Feiertage für § 193 BGB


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
