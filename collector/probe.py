"""Verifica LIVE delle fonti. Va eseguito dove c'è rete (GitHub Actions: workflow "Verifica fonti").

Scrive report.md (leggibile da iPhone nel riepilogo del workflow), report.json e samples/*.json
(risposte reali ridotte, utili per sostituire le fixture sintetiche dei test).
Non stampa mai chiavi o header di autorizzazione.

    python -m collector.probe --out data/probe [--ai-test]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from . import ai as ai_mod
from . import http
from .ai_images import _tile_xy
from .http import SourceError
from .sources import arpa, maps, metar, metno, openmeteo
from .util import iso_utc, now_ts

DESIO = {"id": "desio", "lat": 45.62, "lon": 9.21, "elevation_m": 200}
OM_CANDIDATES = [
    "icon_seamless", "icon_d2", "icon_eu", "icon_global", "ecmwf_ifs", "ecmwf_ifs025", "ecmwf_aifs025_single",
    "gfs_seamless", "gfs_global", "meteofrance_seamless", "meteofrance_arome_france",
    "meteofrance_arome_france_hd", "meteofrance_arpege_europe", "meteoswiss_icon_ch1", "meteoswiss_icon_ch2",
    "italia_meteo_arpae_icon_2i", "ukmo_seamless", "knmi_harmonie_arome_europe", "best_match"]
EUMETSAT_CANDIDATES = ["mtg_fd:rgb_geocolour", "msg_fes:rgb_naturalenhncd", "msg_fes:ir108"]
DPC_CANDIDATES = ["radar:vmi", "radar:sri"]
CONNECT_TIMEOUT = 30


class Report:
    def __init__(self, out: Path):
        self.out = out
        self.items: list[dict] = []
        out.mkdir(parents=True, exist_ok=True)
        (out / "samples").mkdir(exist_ok=True)

    def sample(self, name: str, obj) -> None:
        (self.out / "samples" / f"{name}.json").write_text(
            json.dumps(obj, ensure_ascii=False, indent=1)[:60000], encoding="utf-8")

    def run(self, name: str, fn, *a, **kw):
        t0 = time.monotonic()
        try:
            detail = fn(*a, **kw)
            item = {"name": name, "ok": True, "took_ms": int((time.monotonic() - t0) * 1000), "detail": detail}
        except SourceError as e:
            item = {"name": name, "ok": False, "took_ms": int((time.monotonic() - t0) * 1000),
                    "error": f"{e.kind}: {e}"[:400]}
        except Exception as e:  # noqa: BLE001
            item = {"name": name, "ok": False, "took_ms": int((time.monotonic() - t0) * 1000),
                    "error": f"{type(e).__name__}: {e}"[:400]}
        self.items.append(item)
        print(("OK   " if item["ok"] else "FAIL ") + name + ("" if item["ok"] else "  -> " + item["error"]), flush=True)
        return item

    def markdown(self) -> str:
        lines = [f"# Verifica fonti MeteoMio — {iso_utc(now_ts())}", "",
                 f"Esito: **{sum(i['ok'] for i in self.items)} ok / {sum(not i['ok'] for i in self.items)} falliti** "
                 f"su {len(self.items)} prove.", ""]
        for i in self.items:
            lines.append(f"## {'✅' if i['ok'] else '❌'} {i['name']}  ({i['took_ms']} ms)")
            if not i["ok"]:
                lines += [f"`{i['error']}`", ""]
                continue
            d = i["detail"]
            if isinstance(d, dict):
                for k, v in d.items():
                    s = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v
                    lines.append(f"- **{k}**: {s[:600]}")
            else:
                lines.append(str(d)[:800])
            lines.append("")
        return "\n".join(lines)

    def save(self):
        (self.out / "report.json").write_text(json.dumps(self.items, ensure_ascii=False, indent=1), encoding="utf-8")
        (self.out / "report.md").write_text(self.markdown(), encoding="utf-8")


def cors(url: str, params=None, origin: str = "https://example.github.io") -> str | None:
    try:
        r = requests.get(url, params=params, headers={"Origin": origin}, timeout=CONNECT_TIMEOUT, stream=True)
        v = r.headers.get("access-control-allow-origin")
        r.close()
        return v
    except requests.RequestException:
        return None


# ---------------------------------------------------------------- Open-Meteo
def probe_om_model(rep: Report, model: str):
    params = {"latitude": DESIO["lat"], "longitude": DESIO["lon"], "elevation": DESIO["elevation_m"],
              "timezone": "Europe/Rome", "timeformat": "unixtime", "wind_speed_unit": "kmh", "models": model,
              "hourly": ",".join(openmeteo.HOURLY_MAP.values()), "forecast_days": 7,
              "minutely_15": "precipitation", "forecast_minutely_15": 48}
    j, meta = http.get_json(openmeteo.BASE, params=params, retries=1, timeout=CONNECT_TIMEOUT)
    h = j.get("hourly") or {}
    n = len(h.get("time", []))
    nonnull = {}
    for key, om in openmeteo.HOURLY_MAP.items():
        arr = h.get(om)
        if arr is None:
            arr = h.get(f"{om}_{model}")
        nonnull[key] = None if arr is None else sum(x is not None for x in arr)
    temp = h.get("temperature_2m") or h.get(f"temperature_2m_{model}") or []
    last = max((i for i, v in enumerate(temp) if v is not None), default=-1)
    m = j.get("minutely_15") or {}
    mp = m.get("precipitation") or m.get(f"precipitation_{model}") or []
    if model == "icon_d2":
        rep.sample("openmeteo_icon_d2", {"top_keys": list(j), "elevation": j.get("elevation"),
                                         "hourly_keys": list(h), "first_hours": {k: v[:6] for k, v in h.items()}})
    return {"ore_totali": n, "orizzonte_h_con_temperatura": last + 1, "campioni_non_nulli_per_variabile": nonnull,
            "minutely_15_non_nulli": sum(x is not None for x in mp), "chiavi_con_suffisso": any(k.endswith("_" + model) for k in h)}


def probe_om_current_cors(rep: Report):
    c = cors(openmeteo.BASE, {"latitude": DESIO["lat"], "longitude": DESIO["lon"], "current": "temperature_2m"})
    return {"access-control-allow-origin": c, "fallback_dal_browser_possibile": c in ("*", "https://example.github.io")}


def probe_om_historical(rep: Report):
    end = datetime.now(timezone.utc).date() - timedelta(days=2)
    start = end - timedelta(days=1)
    out = {}
    for model in ("icon_d2", "ecmwf_ifs025", "gfs_global"):
        try:
            j, _ = http.get_json("https://historical-forecast-api.open-meteo.com/v1/forecast", retries=1,
                                 params={"latitude": DESIO["lat"], "longitude": DESIO["lon"], "models": model,
                                         "start_date": start.isoformat(), "end_date": end.isoformat(),
                                         "hourly": "temperature_2m,precipitation,wind_speed_10m"})
            t = j["hourly"].get("temperature_2m") or []
            out[model] = f"ok, {sum(v is not None for v in t)}/{len(t)} valori"
        except SourceError as e:
            out[model] = f"{e.kind}: {str(e)[:120]}"
    return out


# ---------------------------------------------------------------- MET Norway, METAR
def probe_metno(rep: Report, contact: str | None):
    ua = metno.user_agent(contact)
    resp = http.request(metno.BASE, params={"lat": "45.6200", "lon": "9.2100", "altitude": 200},
                        headers={"User-Agent": ua}, retries=1, timeout=CONNECT_TIMEOUT)
    j = resp.json()
    ts = j["properties"]["timeseries"]
    fc = metno.parse(j)
    rep.sample("metno_first_entries", ts[:3])
    inst = ts[0]["data"]["instant"]["details"]
    return {"voci": len(ts), "orizzonte_h": round((fc.time[-1] - fc.time[0]) / 3600),
            "campi_instant": sorted(inst), "campi_next_1h": sorted((ts[0]["data"].get("next_1_hours") or {}).get("details", {})),
            "Expires": resp.headers.get("Expires"), "Last-Modified": resp.headers.get("Last-Modified")}


def probe_metar(rep: Report):
    resp = http.request(metar.BASE, params={"ids": "LIML,LIMC,LIME", "format": "json", "hours": 6},
                        headers={"User-Agent": "MeteoMio/1.0 (uso personale)"}, retries=1, timeout=CONNECT_TIMEOUT)
    j = resp.json()
    rep.sample("metar_records", j[:6])
    parsed = metar.parse(j)
    by = {}
    for r in parsed:
        by.setdefault(r["icao"], []).append(r)
    latest = {k: max(v, key=lambda r: r["t"]) for k, v in by.items()}
    return {"record_grezzi": len(j), "campi_primo_record": sorted(j[0]) if j else None,
            "stazioni": {k: {"n": len(v), "ultimo_utc": iso_utc(latest[k]["t"]),
                             "lat": latest[k]["lat"], "lon": latest[k]["lon"]} for k, v in by.items()},
            "parser_ok_su": f"{len(parsed)}/{len(j)}"}


# ---------------------------------------------------------------- Radar / satellite
def probe_rainviewer(rep: Report):
    j, _ = http.get_json(maps.RAINVIEWER, retries=1, timeout=CONNECT_TIMEOUT)
    d = maps.parse_rainviewer(j)
    rep.sample("rainviewer_json", {k: (v if k not in ("radar", "satellite") else {kk: vv[:2] if isinstance(vv, list) else vv
                                                                                    for kk, vv in v.items()}) for k, v in j.items()})
    last = d["past"][-1]
    res = {"chiavi": sorted(j), "frame_passati": len(d["past"]), "nowcast": len(d["nowcast"]),
           "satellite_presente": "satellite" in j, "host": d["host"], "ultimo_frame_utc": iso_utc(last["t"])}
    x, y, _, _ = _tile_xy(DESIO["lat"], DESIO["lon"], 6)
    tiles = {}
    for z, size in ((6, 256), (6, 512), (7, 256), (8, 256), (10, 256)):
        xx, yy, _, _ = _tile_xy(DESIO["lat"], DESIO["lon"], z)
        url = f"{d['host']}{last['path']}/{size}/{z}/{xx}/{yy}/2/1_1.png"
        try:
            r = requests.get(url, timeout=CONNECT_TIMEOUT)
            tiles[f"z{z}/{size}px"] = f"{r.status_code} {r.headers.get('content-type')} {len(r.content)}B"
        except requests.RequestException as e:
            tiles[f"z{z}/{size}px"] = f"errore {type(e).__name__}"
    res["tile_test"] = tiles
    res["cors_tile"] = cors(f"{d['host']}{last['path']}/256/6/{x}/{y}/2/1_1.png")
    return res


def _caps(wms: str, version: str, extra=None) -> str:
    return http.request(wms, params={"service": "WMS", "request": "GetCapabilities", "version": version, **(extra or {})},
                        retries=1, timeout=60).text


def _layer_names(xml: str) -> list[str]:
    return re.findall(r"<Name>([^<]+)</Name>", xml)


def probe_wms_time(rep: Report, label: str, wms: str, version: str, candidates: list[str], name_filter: str,
                   extra=None, crs_list=("EPSG:3857", "EPSG:4326")):
    xml = _caps(wms, version, extra)
    names = _layer_names(xml)
    matching = [n for n in names if re.search(name_filter, n, re.I)]
    res = {"versione": version, "layer_totali": len(names), f"layer_che_corrispondono_a_{name_filter}": matching[:60],
           "crs_dichiarati": sorted(set(re.findall(r"(?:EPSG:\d+|CRS:84)", xml)))[:12]}
    cand = {}
    getmap = {}
    for c in candidates:
        try:
            dim = maps.parse_time_dimension(xml, c)
            cand[c] = {"passo_s": dim["period_s"], "ultimo_utc": iso_utc(dim["end"]),
                       "eta_min": round((now_ts() - dim["end"]) / 60)}
            t_iso = iso_utc(dim["end"]).replace("Z", ".000Z")
            for crs in crs_list:
                bbox = ("700000,5500000,1500000,6100000" if crs == "EPSG:3857" else
                        ("43.5,6.5,47.5,12.5" if version == "1.3.0" else "6.5,43.5,12.5,47.5"))
                key = "CRS" if version == "1.3.0" else "SRS"
                try:
                    r = requests.get(wms, params={"service": "WMS", "version": version, "request": "GetMap", "layers": c,
                                                  "styles": "", key.lower(): crs, "width": 256, "height": 256, "bbox": bbox,
                                                  "format": "image/png", "transparent": "true", "time": t_iso},
                                     timeout=45)
                    getmap[f"{c} {crs}"] = f"{r.status_code} {r.headers.get('content-type')} {len(r.content)}B"
                    if r.status_code == 200 and r.headers.get("content-type", "").startswith("image/") and crs == "EPSG:3857":
                        getmap["cors_getmap"] = r.headers.get("access-control-allow-origin")
                except requests.RequestException as e:
                    getmap[f"{c} {crs}"] = f"errore {type(e).__name__}"
        except SourceError as e:
            cand[c] = f"{e.kind}: {str(e)[:100]}"
    res["candidati"] = cand
    res["getmap"] = getmap
    return res


def probe_gibs(rep: Report):
    wms = "https://gibs.earthdata.nasa.gov/wms/epsg3857/best/wms.cgi"
    xml = _caps(wms, "1.3.0")
    names = [n for n in _layer_names(xml) if "TrueColor" in n]
    day = (datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat()
    layer = next((n for n in names if n.startswith("MODIS_Terra_CorrectedReflectance_TrueColor")), names[0] if names else None)
    gm = None
    if layer:
        r = requests.get(wms, params={"service": "WMS", "version": "1.3.0", "request": "GetMap", "layers": layer, "styles": "",
                                      "crs": "EPSG:3857", "width": 256, "height": 256, "bbox": "700000,5500000,1500000,6100000",
                                      "format": "image/jpeg", "time": day}, timeout=60)
        gm = f"{r.status_code} {r.headers.get('content-type')} {len(r.content)}B cors={r.headers.get('access-control-allow-origin')}"
    return {"layer_truecolor": names[:20], "getmap_ieri": gm, "giorno": day,
            "nota": "GIBS true color è giornaliero (polare): non sostituisce Meteosat per le nubi in tempo reale"}


# ---------------------------------------------------------------- ARPA Lombardia
def probe_arpa(rep: Report):
    host = arpa.HOST
    sample, _ = http.get_json(f"{host}/resource/{arpa.REGISTRY}.json", params={"$limit": 3}, retries=1, timeout=60)
    rep.sample("arpa_registry_rows", sample)
    res = {"campi_anagrafica": sorted(sample[0]) if sample else None}
    rows, _ = http.get_json(f"{host}/resource/{arpa.REGISTRY}.json", params={"$q": "Desio", "$limit": 200}, retries=1)
    res["righe_per_q=Desio"] = len(rows)
    allrows, _ = http.get_json(f"{host}/resource/{arpa.REGISTRY}.json",
                               params={"$where": "datastop IS NULL", "$limit": 5000}, retries=1, timeout=90)
    res["sensori_attivi_totali"] = len(allrows)
    res["tipologie_presenti"] = sorted({str(r.get("tipologia")) for r in allrows})[:40]
    chosen = arpa.find_sensors(allrows, max_per_kind=3, place=DESIO, max_km=25)
    res["sensori_scelti_vicini"] = {k: [{"idsensore": r.get("idsensore"), "stazione": r.get("nomestazione"),
                                         "tipologia": r.get("tipologia"), "unita": r.get("unit_dimisura"),
                                         "lat": r.get("lat"), "lng": r.get("lng"), "quota": r.get("quota")} for r in v]
                                    for k, v in chosen.items()}
    ids = [r["idsensore"] for v in chosen.values() for r in v if "idsensore" in r]
    if ids:
        meas, _ = http.get_json(f"{host}/resource/{arpa.MEASURES}.json", retries=1, timeout=60,
                                params={"$where": "idsensore in(" + ",".join(f"'{i}'" for i in ids) + ")",
                                        "$order": "data DESC", "$limit": 12})
        rep.sample("arpa_measure_rows", meas)
        res["ultime_misure"] = meas[:6]
        res["suggerimento"] = ("Per usare ARPA metti in config/places.json: \"arpa_sensor_ids\": " +
                               json.dumps([str(i) for i in ids]) + ". Controlla prima il fuso orario del campo 'data'.")
    return res


# ---------------------------------------------------------------- AI
def probe_ai(rep: Report, env, do_generation: bool):
    out = {}
    for p in ai_mod.default_providers(env, timeout=60):
        entry = {"chiave_presente": p.configured()}
        if not p.configured():
            out[p.name] = entry
            continue
        try:
            if isinstance(p, ai_mod.GeminiProvider):
                resp = http.request(f"{p.BASE}/models", params={"pageSize": 200}, headers=p._headers(), retries=1)
                allm = [m.get("name", "").replace("models/", "") for m in resp.json().get("models", [])]
                entry["modelli_totali"] = len(allm)
                entry["scelti_dal_codice"] = ai_mod.choose_gemini_models(resp.json(), 3)
                entry["gemini_flash_visibili"] = [m for m in allm if "flash" in m][:15]
            elif isinstance(p, ai_mod.GroqProvider):
                resp = http.request(f"{p.BASE}/models", headers=p._headers(), retries=1)
                ids = sorted(m.get("id") for m in resp.json().get("data", []))
                entry["modelli_totali"] = len(ids)
                entry["modelli"] = ids[:40]
                entry["scelto_dal_codice"] = next((m for m in p.PREFER if m in ids), None)
            else:
                resp = http.request(f"{p.BASE}/models", headers=p._headers(), retries=1)
                free = sorted(m["id"] for m in resp.json().get("data", []) if str(m.get("id", "")).endswith(":free"))
                entry["modelli_free"] = len(free)
                entry["esempi_free"] = free[:20]
            rl = {k: v for k, v in resp.headers.items() if k.lower().startswith(("x-ratelimit", "retry-after"))}
            if rl:
                entry["header_limiti"] = rl
            if do_generation:
                t0 = time.monotonic()
                txt, model = p.generate("Rispondi SOLO con JSON.", 'Restituisci {"ok": true, "n": 3}')
                entry["generazione_test"] = {"modello": model, "ms": int((time.monotonic() - t0) * 1000),
                                             "risposta": txt[:120]}
        except (SourceError, ai_mod.AIError) as e:
            entry["errore"] = f"{getattr(e, 'kind', 'error')}: {str(e)[:200]}"
        out[p.name] = entry
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/probe")
    ap.add_argument("--ai-test", action="store_true", help="1 generazione minima per provider configurato")
    a = ap.parse_args(argv)
    rep = Report(Path(a.out))
    env = os.environ
    for m in OM_CANDIDATES:
        rep.run(f"Open-Meteo modello {m}", probe_om_model, rep, m)
        time.sleep(0.4)
    rep.run("Open-Meteo CORS (fallback dal browser)", probe_om_current_cors, rep)
    rep.run("Open-Meteo Historical Forecast API", probe_om_historical, rep)
    rep.run("MET Norway Locationforecast", probe_metno, rep, env.get("METNO_CONTACT"))
    rep.run("METAR LIML/LIMC/LIME", probe_metar, rep)
    rep.run("Radar RainViewer", probe_rainviewer, rep)
    rep.run("Radar Protezione Civile (WMS 1.1.1)", probe_wms_time, rep, "dpc", maps.DPC_WMS, "1.1.1",
            DPC_CANDIDATES, "radar|sri|vmi", {"TILED": "true"})
    rep.run("Satellite EUMETSAT View (WMS 1.3.0)", probe_wms_time, rep, "eumetsat", maps.EUMETSAT_WMS, "1.3.0",
            EUMETSAT_CANDIDATES, r"^(msg|mtg)")
    rep.run("Satellite DWD (elenco layer)", lambda r: {"layer": [n for n in _layer_names(
        _caps("https://maps.dwd.de/geoserver/dwd/wms", "1.3.0")) if re.search(r"satell|meteosat|sat", n, re.I)][:40]}, rep)
    rep.run("NASA GIBS true color", probe_gibs, rep)
    rep.run("ARPA Lombardia (dati.lombardia.it)", probe_arpa, rep)
    rep.run("Provider AI (modelli e limiti)", probe_ai, rep, env, a.ai_test)
    rep.save()
    bad = [i["name"] for i in rep.items if not i["ok"]]
    print(f"\nFinito: {len(rep.items) - len(bad)} ok, {len(bad)} falliti")
    return 0


if __name__ == "__main__":
    sys.exit(main())
