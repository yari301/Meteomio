"""ARPA Lombardia - dati aperti su dati.lombardia.it (API Socrata/SODA).

Cosa è confermato (da codice pubblico di terzi, quindi da ricontrollare):
- anagrafica sensori: dataset `nf78-nj6b` (idsensore, tipologia, idstazione, quota, datastop...)
- misure: dataset `647i-nhxk` (idsensore, data, valore, stato); stato VA/VV = validato,
  valore -9999 = non valido.
NON confermato: nomi esatti dei campi con nome stazione/coordinate, unità di misura,
intervallo di campionamento della precipitazione e FUSO ORARIO dei timestamp `data`
(potrebbe essere UTC+1 fisso invece di UTC: qui sono trattati come UTC finché il probe
non dimostra altro). Per questo usiamo solo valori con unità riconosciuta e il workflow
"verifica fonti" stampa l'anagrafica reale e l'ultimo timestamp.
"""
from __future__ import annotations

from .. import http
from ..http import SourceError
from ..util import iso_utc, num, parse_iso

HOST = "https://www.dati.lombardia.it"
REGISTRY = "nf78-nj6b"
MEASURES = "647i-nhxk"

UNIT_TO_KMH = {"m/s": 3.6, "km/h": 1.0}


def classify(tipologia: str) -> str | None:
    t = (tipologia or "").lower()
    if "temperatura" in t:
        return "temp"
    if "precipitazion" in t:
        return "precip"
    if "vento" in t and "veloc" in t:
        return "wind"
    return None


def _dist(place: dict | None, r: dict) -> float:
    """Distanza dal luogo se l'anagrafica ha lat/lng numerici, altrimenti molto grande."""
    if not place:
        return 1e9
    la, lo = num(r.get("lat")), num(r.get("lng"))
    if la is None or lo is None:
        return 1e9
    from .metar import distance_km
    return distance_km(place["lat"], place["lon"], la, lo)


def find_sensors(rows: list[dict], max_per_kind: int = 1, place: dict | None = None,
                 max_km: float = 25.0) -> dict[str, list[dict]]:
    """Dai risultati dell'anagrafica sceglie i sensori attivi per tipo, i più vicini al luogo.

    Se i campi lat/lng non esistono (non confermati) l'ordine resta quello dell'API.
    Con coordinate disponibili scarta i sensori oltre `max_km`.
    """
    out: dict[str, list[dict]] = {"temp": [], "precip": [], "wind": []}
    rows = sorted(rows, key=lambda r: _dist(place, r))
    for r in rows:
        d = _dist(place, r)
        if place and d < 1e8 and d > max_km:
            continue
        kind = classify(str(r.get("tipologia", "")))
        if not kind:
            continue
        if r.get("datastop"):  # sensore dismesso
            continue
        if len(out[kind]) < max_per_kind:
            out[kind].append(r)
    return out


def _where_in(ids: list[str], quoted: bool) -> str:
    inner = ",".join(f"'{i}'" if quoted else str(i) for i in ids)
    return f"idsensore in({inner})"


def fetch(place: dict, now: int, window_h: int = 2, host: str = HOST, session=None) -> dict:
    query = place.get("arpa_query")
    sensor_ids = place.get("arpa_sensor_ids")
    registry_rows: list[dict] = []
    if not sensor_ids:
        if not query:
            raise SourceError("ARPA non configurata per questo luogo (arpa_query / arpa_sensor_ids)",
                              kind="config")
        rows, _ = http.get_json(f"{host}/resource/{REGISTRY}.json",
                                params={"$q": query, "$limit": 500}, session=session)
        if not isinstance(rows, list) or not rows:
            raise SourceError(f"ARPA: nessun sensore trovato per '{query}'", kind="no_data")
        registry_rows = rows
        chosen = find_sensors(rows, place=place)
        sensor_ids = [r["idsensore"] for v in chosen.values() for r in v if "idsensore" in r]
        if not sensor_ids:
            raise SourceError("ARPA: nessun sensore meteo attivo tra i risultati", kind="no_data")
    meta_by_id = {str(r.get("idsensore")): r for r in registry_rows}
    since = iso_utc(now - window_h * 3600).replace("Z", "")
    data = None
    for quoted in (True, False):
        try:
            data, _ = http.get_json(
                f"{host}/resource/{MEASURES}.json",
                params={"$where": f"{_where_in([str(i) for i in sensor_ids], quoted)} AND data > '{since}'",
                        "$order": "data DESC", "$limit": 500},
                session=session)
            break
        except SourceError as e:
            if e.status == 400 and quoted:
                continue
            raise
    if not isinstance(data, list):
        raise SourceError("ARPA: risposta misure non valida", kind="parse")
    series: dict[str, list[tuple[int, float]]] = {}
    for r in data:
        if r.get("stato") not in ("VA", "VV"):
            continue
        v = num(r.get("valore"))
        if v is None or v == -9999:
            continue
        try:
            t = parse_iso(str(r["data"]))
        except (KeyError, ValueError):
            continue
        series.setdefault(str(r.get("idsensore")), []).append((t, v))
    if not series:
        raise SourceError("ARPA: nessuna misura validata nella finestra", kind="no_data")
    out: dict = {"kind": "observed_arpa", "sensors": {}}
    for sid, pts in series.items():
        pts.sort(reverse=True)
        meta = meta_by_id.get(sid, {})
        kind = classify(str(meta.get("tipologia", ""))) if meta else None
        unit = str(meta.get("unit_dimisura", "")).strip() if meta else ""
        out["sensors"][sid] = {"kind": kind, "unit": unit or None, "latest_t": pts[0][0],
                               "latest": pts[0][1], "n": len(pts)}
    # valori sintetici solo con unità riconosciuta
    for sid, s in out["sensors"].items():
        if s["kind"] == "temp" and (s["unit"] in (None, "°C", "C")):
            out.setdefault("temp", s["latest"])
            out["t"] = max(out.get("t", 0), s["latest_t"])
        elif s["kind"] == "wind" and s["unit"] in UNIT_TO_KMH:
            out.setdefault("wind", round(s["latest"] * UNIT_TO_KMH[s["unit"]], 1))
    return out
