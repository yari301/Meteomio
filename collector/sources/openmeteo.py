"""Open-Meteo: una richiesta per modello, così un modello non valido non ferma gli altri.

Note verificate sulla documentazione ufficiale (open-meteo.com/en/docs):
- `timeformat=unixtime` è necessario per orari corretti a cavallo del cambio ora legale
  (con `timezone` il server ignora le variazioni DST dentro l'intervallo).
- `precipitation_probability` esiste solo per i modelli ensemble: per gli altri è null.
- minutely_15 è nativo solo per l'Europa centrale (ICON-D2, AROME) e il Nord America.
- `elevation` sostituisce il DEM a 90 m usato per il downscaling.
I NOMI API dei modelli (`icon_d2`, ...) NON sono nella pagina docs (solo nomi di
visualizzazione): vanno confermati dal workflow "verifica fonti".
"""
from __future__ import annotations

from .. import http
from ..http import SourceError
from ..util import num
from .base import Forecast

BASE = "https://api.open-meteo.com/v1/forecast"

# nome interno -> nome variabile Open-Meteo (orario)
HOURLY_MAP = {
    "temp": "temperature_2m",
    "precip": "precipitation",
    "pop": "precipitation_probability",
    "snow": "snowfall",
    "snow_depth": "snow_depth",
    "wind": "wind_speed_10m",
    "gust": "wind_gusts_10m",
    "cloud": "cloud_cover",
    "fzl": "freezing_level_height",
    "uv": "uv_index",
    "pres": "pressure_msl",
    "cape": "cape",
    "wcode": "weather_code",
}

CURRENT_VARS = ["temperature_2m", "relative_humidity_2m", "precipitation",
                "weather_code", "cloud_cover", "pressure_msl", "wind_speed_10m",
                "wind_gusts_10m", "wind_direction_10m"]


def _pick(block: dict, var: str, model_id: str | None):
    """Con più modelli le chiavi hanno il suffisso _<modello>; con uno solo no."""
    if var in block:
        return block[var]
    if model_id and f"{var}_{model_id}" in block:
        return block[f"{var}_{model_id}"]
    return None


def parse_hourly(j: dict, model_id: str, label: str) -> Forecast:
    h = j.get("hourly")
    if not isinstance(h, dict) or not h.get("time"):
        raise SourceError("risposta senza blocco 'hourly'", kind="parse")
    times = [int(t) for t in h["time"]]
    n = len(times)
    out: dict[str, list] = {}
    for key, om in HOURLY_MAP.items():
        arr = _pick(h, om, model_id)
        if arr is None:
            out[key] = [None] * n
        else:
            out[key] = [num(x) for x in arr]
            if len(out[key]) != n:
                raise SourceError(f"lunghezza variabile {om} incoerente", kind="parse")
    if not any(v is not None for v in out["temp"]):
        raise SourceError("modello senza dati di temperatura per questo luogo", kind="no_data")
    meta = {"model": model_id, "elevation": j.get("elevation"),
            "grid_lat": j.get("latitude"), "grid_lon": j.get("longitude"),
            "utc_offset_seconds": j.get("utc_offset_seconds")}
    return Forecast(model_id, label, times, [3600] * n, out, meta)


def parse_minutely(j: dict, model_id: str) -> dict | None:
    m = j.get("minutely_15")
    if not isinstance(m, dict) or not m.get("time"):
        return None
    arr = _pick(m, "precipitation", model_id)
    if arr is None:
        return None
    vals = [num(x) for x in arr]
    if not any(v is not None for v in vals):
        return None
    return {"time": [int(t) for t in m["time"]], "precip": vals}


def fetch_model(place: dict, model: dict, base: str = BASE, session=None) -> Forecast:
    params = {
        "latitude": place["lat"], "longitude": place["lon"],
        "timezone": "Europe/Rome", "timeformat": "unixtime",
        "wind_speed_unit": "kmh", "models": model["id"],
        "hourly": ",".join(HOURLY_MAP.values()), "forecast_days": 7,
    }
    if place.get("elevation_m") is not None:
        params["elevation"] = place["elevation_m"]  # quota reale, non il DEM a 90 m
    if model.get("minutely"):
        params["minutely_15"] = "precipitation"
        params["forecast_minutely_15"] = 48
    j, _ = http.get_json(base, params=params, session=session)
    fc = parse_hourly(j, model["id"], model.get("label", model["id"]))
    mm = parse_minutely(j, model["id"]) if model.get("minutely") else None
    if mm:
        fc.meta["minutely_15"] = mm
    return fc


def fetch_current(place: dict, base: str = BASE, session=None) -> dict:
    """Stato attuale secondo Open-Meteo. È un'ANALISI DI MODELLO, non un'osservazione."""
    params = {
        "latitude": place["lat"], "longitude": place["lon"],
        "timezone": "Europe/Rome", "timeformat": "unixtime", "wind_speed_unit": "kmh",
        "current": ",".join(CURRENT_VARS),
    }
    if place.get("elevation_m") is not None:
        params["elevation"] = place["elevation_m"]
    j, _ = http.get_json(base, params=params, session=session)
    c = j.get("current")
    if not isinstance(c, dict) or "time" not in c:
        raise SourceError("risposta senza blocco 'current'", kind="parse")
    return {
        "t": int(c["time"]), "temp": num(c.get("temperature_2m")),
        "humidity": num(c.get("relative_humidity_2m")),
        "precip": num(c.get("precipitation")), "wcode": num(c.get("weather_code")),
        "cloud": num(c.get("cloud_cover")), "pres": num(c.get("pressure_msl")),
        "wind": num(c.get("wind_speed_10m")), "gust": num(c.get("wind_gusts_10m")),
        "wdir": num(c.get("wind_direction_10m")),
        "kind": "model_analysis",
    }

