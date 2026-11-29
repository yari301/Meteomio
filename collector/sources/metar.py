"""METAR da aviationweather.gov (NOAA), osservazioni reali di LIML / LIMC / LIME.

Documentazione letta (aviationweather.gov/data/api): endpoint /api/data/metar con
parametri ids, format (json), hours, bbox. I NOMI dei campi JSON non sono documentati
nelle pagine lette: il parser accetta alias e il workflow "verifica fonti" stampa
il primo record reale per confermarli.
"""
from __future__ import annotations

import math

from .. import http
from ..http import SourceError
from ..util import num, parse_iso

BASE = "https://aviationweather.gov/api/data/metar"
KT_TO_KMH = 1.852
PRECIP_WX = ("RA", "DZ", "SN", "SG", "GR", "GS", "PL", "SH", "TS", "UP")


def _first(rec: dict, *keys):
    for k in keys:
        if k in rec and rec[k] is not None:
            return rec[k]
    return None


def _obs_time(rec: dict) -> int | None:
    t = _first(rec, "obsTime")
    if isinstance(t, (int, float)):
        return int(t)
    t = _first(rec, "reportTime", "receiptTime", "observed")
    if isinstance(t, str):
        try:
            return parse_iso(t.replace(" ", "T"))
        except ValueError:
            return None
    return None


def _pressure_hpa(v):
    f = num(v)
    if f is None:
        return None
    return round(f * 33.8639, 1) if f < 40 else round(f, 1)  # inHg -> hPa se serve


def _visibility_km(v):
    if isinstance(v, str):
        v = v.replace("+", "")
    f = num(v)
    return None if f is None else round(f * 1.609, 1)  # miglia statutarie -> km (METAR US)


def parse_record(rec: dict) -> dict | None:
    t = _obs_time(rec)
    icao = _first(rec, "icaoId", "station_id", "stationId", "icao")
    temp = num(_first(rec, "temp", "temperature"))
    if t is None or icao is None or temp is None:
        return None
    wspd = num(_first(rec, "wspd", "wind_speed_kt"))
    wgst = num(_first(rec, "wgst", "wind_gust_kt"))
    wx = _first(rec, "wxString", "wx_string") or ""
    return {
        "icao": str(icao), "t": t, "temp": temp,
        "dewp": num(_first(rec, "dewp", "dewpoint")),
        "wdir": num(_first(rec, "wdir", "wind_dir_degrees")),
        "wind": None if wspd is None else round(wspd * KT_TO_KMH, 1),
        "gust": None if wgst is None else round(wgst * KT_TO_KMH, 1),
        "pres": _pressure_hpa(_first(rec, "altim", "slp")),
        "vis_km": _visibility_km(_first(rec, "visib")),
        "wx": wx, "raining": any(code in wx for code in PRECIP_WX),
        "raw": _first(rec, "rawOb", "raw_text"),
        "lat": num(_first(rec, "lat")), "lon": num(_first(rec, "lon")),
    }


def parse(j) -> list[dict]:
    if not isinstance(j, list):
        raise SourceError("METAR: attesa una lista JSON", kind="parse")
    out = [p for p in (parse_record(r) for r in j if isinstance(r, dict)) if p]
    if not out:
        raise SourceError("METAR: nessun record utilizzabile", kind="no_data")
    return out


def distance_km(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def fetch(stations: list[str], hours: int = 6, base: str = BASE, session=None) -> dict:
    params = {"ids": ",".join(stations), "format": "json", "hours": hours}
    j, _ = http.get_json(base, params=params,
                         headers={"User-Agent": "MeteoMio/1.0 (uso personale)"}, session=session)
    recs = parse(j)
    by: dict[str, list[dict]] = {}
    for r in recs:
        by.setdefault(r["icao"], []).append(r)
    for v in by.values():
        v.sort(key=lambda r: r["t"], reverse=True)
    return {"stations": by, "latest": {k: v[0] for k, v in by.items()}}


def combine_latest(latest: dict[str, dict], place: dict, max_age_s: int, now: int) -> dict | None:
    """Osservazione "attuale" per il luogo: media pesata 1/d² delle stazioni recenti."""
    rows = []
    for icao, r in latest.items():
        if now - r["t"] > max_age_s:
            continue
        if r.get("lat") is not None and r.get("lon") is not None:
            d = max(distance_km(place["lat"], place["lon"], r["lat"], r["lon"]), 1.0)
        else:
            d = 30.0
        rows.append((1.0 / d ** 2, r))
    if not rows:
        return None
    wsum = sum(w for w, _ in rows)

    def wavg(key):
        vals = [(w, r[key]) for w, r in rows if r.get(key) is not None]
        if not vals:
            return None
        ws = sum(w for w, _ in vals)
        return round(sum(w * v for w, v in vals) / ws, 1)

    return {
        "t": max(r["t"] for _, r in rows), "temp": wavg("temp"), "wind": wavg("wind"),
        "gust": wavg("gust"), "pres": wavg("pres"),
        "raining": any(r["raining"] for _, r in rows),
        "wx": " ".join(sorted({r["wx"] for _, r in rows if r["wx"]})),
        "stations": sorted(r["icao"] for _, r in rows), "kind": "observed_metar",
        "weight_total": round(wsum, 4),
    }
