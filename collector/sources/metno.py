"""MET Norway Locationforecast 2.0.

Regole dei Termini d'uso (api.met.no/doc/TermsOfService, lette il 26/11/2026):
- User-Agent identificativo con contatto (email o sito); stringhe finte = ban.
- Coordinate troncate a max 4 decimali (5+ => 403).
- Rispettare Expires e If-Modified-Since; non ripetere richieste prima di Expires.
- Licenza CC BY 4.0: attribuzione obbligatoria (mostrata nella UI).
- Non usare "Yr" nel nome del servizio.
I campi esatti del JSON compact vanno confermati dal workflow "verifica fonti":
il parser legge tutto in modo difensivo (.get) e salta ciò che manca.
"""
from __future__ import annotations

from pathlib import Path

from .. import http
from ..http import SourceError
from ..util import num, parse_iso
from .base import Forecast

BASE = "https://api.met.no/weatherapi/locationforecast/2.0/compact"
MS_TO_KMH = 3.6


def user_agent(contact: str | None) -> str:
    if not contact or "@" not in contact and "." not in contact:
        raise SourceError("METNO_CONTACT mancante: MET Norway richiede un User-Agent con contatto reale",
                          kind="config")
    return f"MeteoMio/1.0 (uso personale; contatto: {contact})"


def parse(j: dict, label: str = "MET Norway") -> Forecast:
    try:
        ts = j["properties"]["timeseries"]
    except (KeyError, TypeError):
        raise SourceError("risposta senza properties.timeseries", kind="parse")
    if not ts:
        raise SourceError("timeseries vuota", kind="parse")
    times: list[int] = []
    steps: list[int] = []
    cols: dict[str, list] = {k: [] for k in
                             ("temp", "precip", "pop", "snow", "snow_depth", "wind", "gust",
                              "cloud", "fzl", "uv", "pres", "cape", "wcode")}
    for e in ts:
        data = e.get("data") or {}
        inst = (data.get("instant") or {}).get("details") or {}
        n1 = data.get("next_1_hours")
        n6 = data.get("next_6_hours")
        if n1:
            step, det = 3600, n1.get("details") or {}
        elif n6:
            step, det = 21600, n6.get("details") or {}
        else:
            continue  # ultimo punto senza intervallo successivo
        times.append(parse_iso(e["time"]))
        steps.append(step)
        cols["temp"].append(num(inst.get("air_temperature")))
        cols["precip"].append(num(det.get("precipitation_amount")))
        cols["pop"].append(num(det.get("probability_of_precipitation")))
        cols["snow"].append(None)
        cols["snow_depth"].append(None)
        w = num(inst.get("wind_speed"))
        cols["wind"].append(None if w is None else w * MS_TO_KMH)
        g = num(inst.get("wind_speed_of_gust"))
        cols["gust"].append(None if g is None else g * MS_TO_KMH)
        cols["cloud"].append(num(inst.get("cloud_area_fraction")))
        cols["fzl"].append(None)
        cols["uv"].append(num(inst.get("ultraviolet_index_clear_sky")))
        cols["pres"].append(num(inst.get("air_pressure_at_sea_level")))
        cols["cape"].append(None)
        cols["wcode"].append(None)
    if not times:
        raise SourceError("nessuno step utilizzabile", kind="parse")
    if not any(v is not None for v in cols["temp"]):
        raise SourceError("nessuna temperatura nella risposta", kind="parse")
    meta = {"updated_at": (j.get("properties", {}).get("meta") or {}).get("updated_at"),
            "license": "CC BY 4.0 - MET Norway"}
    return Forecast("metno", label, times, steps, cols, meta)


def fetch(place: dict, contact: str | None, cache_dir: Path, base: str = BASE, session=None) -> Forecast:
    ua = user_agent(contact)
    params = {"lat": f"{place['lat']:.4f}", "lon": f"{place['lon']:.4f}"}
    if place.get("elevation_m") is not None:
        params["altitude"] = int(round(place["elevation_m"]))
    cache_path = cache_dir / f"metno_{place['id']}.json"
    j, _ = http.get_json_cached(base, cache_path, params=params,
                                headers={"User-Agent": ua, "Accept-Encoding": "gzip, deflate"},
                                session=session)
    return parse(j)
