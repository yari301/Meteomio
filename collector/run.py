"""Ciclo di raccolta MeteoMio: fonti -> consenso -> AI -> JSON.

Uso:  python -m collector.run --data-dir data
Esce con 0 anche se alcune fonti falliscono; con 3 solo se NESSUNA previsione è arrivata
(in quel caso latest.json NON viene sovrascritto: la UI mostra l'ultimo dato buono con la
sua età reale, e status.json racconta cosa è andato storto).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import ai as ai_mod
from . import ai_images, consensus, history
from .sources import arpa, maps, metar, metno, openmeteo
from .sources.base import SourceResult, safe_call
from .util import iso_local, iso_utc, now_ts, read_json, write_json_atomic

SCHEMA = 1
ROLE = {"forecast": "forecast", "obs": "obs", "map": "map"}


def _ep(endpoints: dict, key: str, default: str) -> str:
    return endpoints.get(key) or default


def collect(places: list[dict], cfg: dict, env, cache_dir: Path, now: int,
            endpoints: dict) -> tuple[dict, dict]:
    """Esegue tutte le richieste in parallelo. Ritorna (per_place, global_results)."""
    jobs: list[tuple[str, str | None, str, str, callable]] = []  # key, place_id, id, role, label, fn
    metar_cfg = cfg.get("metar") or {}
    stations = sorted({s for p in places for s in p.get("metar", [])})
    om_base = _ep(endpoints, "openmeteo", openmeteo.BASE)

    def add(place_id, sid, role, label, fn):
        jobs.append((f"{sid}@{place_id or '*'}", place_id, sid, role, label, fn))

    for p in places:
        for m in cfg.get("openmeteo_models", []):
            add(p["id"], m["id"], "forecast", m.get("label", m["id"]),
                lambda p=p, m=m: openmeteo.fetch_model(p, m, base=om_base))
        if cfg.get("metno", True):
            add(p["id"], "metno", "forecast", "MET Norway",
                lambda p=p: metno.fetch(p, env.get("METNO_CONTACT"), cache_dir,
                                        base=_ep(endpoints, "metno", metno.BASE)))
        add(p["id"], "om_current", "obs", "Open-Meteo (analisi attuale)",
            lambda p=p: openmeteo.fetch_current(p, base=om_base))
        if p.get("arpa_query") or p.get("arpa_sensor_ids"):
            add(p["id"], "arpa", "obs", "ARPA Lombardia",
                lambda p=p: arpa.fetch(p, now, host=_ep(endpoints, "arpa", arpa.HOST)))
    if stations:
        add(None, "metar", "obs", "METAR aviationweather.gov",
            lambda: metar.fetch(stations, hours=metar_cfg.get("hours", 6),
                                base=_ep(endpoints, "metar", metar.BASE)))
    if cfg.get("rainviewer", True):
        add(None, "rainviewer", "map", "Radar RainViewer",
            lambda: maps.fetch_rainviewer(url=_ep(endpoints, "rainviewer", maps.RAINVIEWER)))
    dpc = cfg.get("dpc")
    if dpc:
        add(None, "dpc_radar", "map", "Radar Protezione Civile",
            lambda: maps.fetch_dpc(dpc["layers"], wms=_ep(endpoints, "dpc", maps.DPC_WMS),
                                   n_frames=dpc.get("frames", 24)))
    eu = cfg.get("eumetsat")
    if eu:
        add(None, "eumetsat", "map", "Satellite EUMETSAT",
            lambda: maps.fetch_eumetsat(eu["layers"], wms=_ep(endpoints, "eumetsat", maps.EUMETSAT_WMS),
                                        n_frames=eu.get("frames", 6)))

    def run(job):
        _key, _pid, sid, _role, label, fn = job
        return safe_call(sid, label, fn)

    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(run, jobs))
    per_place: dict[str, dict[str, SourceResult]] = {p["id"]: {} for p in places}
    glob: dict[str, SourceResult] = {}
    roles: dict[str, str] = {}
    for job, res in zip(jobs, results):
        _key, pid, sid, role, _label, _fn = job
        roles[sid] = role
        (per_place[pid] if pid else glob)[sid] = res
    return {"places": per_place, "global": glob, "roles": roles}, roles


def aggregate_status(collected: dict, state: dict, now: int) -> list[dict]:
    """Una riga per fonte (aggregando i luoghi) con ultimo successo/errore persistenti."""
    by: dict[str, list[tuple[str | None, SourceResult]]] = {}
    for pid, d in collected["places"].items():
        for sid, r in d.items():
            by.setdefault(sid, []).append((pid, r))
    for sid, r in collected["global"].items():
        by.setdefault(sid, []).append((None, r))
    st = state.setdefault("sources", {})
    rows = []
    for sid, items in by.items():
        ok = all(r.ok for _, r in items)
        any_ok = any(r.ok for _, r in items)
        first_bad = next(((p, r) for p, r in items if not r.ok), None)
        e = st.setdefault(sid, {})
        if any_ok:
            e["last_ok"] = now
        if not ok:
            e["last_error"] = now
            e["last_error_msg"] = f"{first_bad[0] or 'globale'}: {first_bad[1].error}"[:300]
            e["fail_streak"] = e.get("fail_streak", 0) + 1
        else:
            e["fail_streak"] = 0
        rows.append({
            "id": sid, "label": items[0][1].label, "role": collected["roles"][sid],
            "ok": ok, "partial": any_ok and not ok,
            "error": None if ok else e["last_error_msg"],
            "error_kind": None if ok else first_bad[1].error_kind,
            "took_ms": max(r.took_ms for _, r in items),
            "last_ok": iso_utc(e["last_ok"]) if e.get("last_ok") else None,
            "last_error": iso_utc(e["last_error"]) if e.get("last_error") else None,
            "fail_streak": e["fail_streak"]})
    rows.sort(key=lambda r: ({"forecast": 0, "obs": 1, "map": 2}[r["role"]], r["id"]))
    return rows


def pick_observation(place: dict, d: dict, metar_res: SourceResult | None, max_age_s: int, now: int):
    """Ritorna (observed, sources). observed = misura reale migliore; mai l'analisi di modello."""
    srcs: dict = {}
    observed = None
    if metar_res and metar_res.ok:
        latest = {k: v for k, v in metar_res.payload["latest"].items() if k in set(place.get("metar", []))}
        comb = metar.combine_latest(latest, place, max_age_s, now)
        if comb:
            srcs["metar"] = comb
            observed = comb
    a = d.get("arpa")
    if a and a.ok and a.payload.get("temp") is not None:
        ap = {"t": a.payload["t"], "temp": a.payload["temp"], "wind": a.payload.get("wind"),
              "raining": None, "kind": "observed_arpa"}
        srcs["arpa"] = ap
        if observed is None and now - ap["t"] <= max_age_s:
            observed = ap
    c = d.get("om_current")
    if c and c.ok:
        srcs["model_current"] = c.payload
    return observed, srcs


def _hash(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def run_cycle(cfg: dict, places_cfg: dict, env, data_dir: Path, now: int | None = None,
              endpoints: dict | None = None, providers: list | None = None,
              synthetic: bool = False, log=print) -> dict:
    now = now or now_ts()
    endpoints = endpoints or {}
    places = places_cfg["places"]
    data_dir.mkdir(parents=True, exist_ok=True)
    state = read_json(data_dir / "state.json", {}) or {}
    collected, _ = collect(places, cfg, env, data_dir / "cache", now, endpoints)
    status = aggregate_status(collected, state, now)
    for s in status:
        flag = "ok  " if s["ok"] else ("PART" if s["partial"] else "FAIL")
        log(f"[{flag}] {s['role']:8s} {s['id']:32s} {s['took_ms']:6d} ms"
            + ("" if s["ok"] else f"  {s['error_kind']}: {s['error']}"))

    store = history.HistoryStore(data_dir / "history")
    glob = collected["global"]
    max_age = int(cfg.get("metar", {}).get("max_age_min", 120)) * 60
    # pesi: calcolati dallo storico PRIMA di usarli (finestra mobile 30 giorni)
    scores, weights = store.scores_and_weights(now)

    place_out, primary = [], None
    for p in places:
        d = collected["places"][p["id"]]
        fcs = {sid: r.forecast for sid, r in d.items() if r.ok and r.forecast is not None}
        observed, osrc = pick_observation(p, d, glob.get("metar"), max_age, now)
        entry = {"id": p["id"], "label": p["label"], "lat": p["lat"], "lon": p["lon"],
                 "elevation_m": p.get("elevation_m"), "observed": observed, "obs_sources": osrc,
                 "forecast_sources": {sid: f.label for sid, f in fcs.items()}, "consensus": None}
        if fcs:
            entry["consensus"] = consensus.build_consensus(fcs, now, weight_fn=weights)
            store.update(fcs, p["id"], observed, now)
        else:
            store.update({}, p["id"], observed, now)
        place_out.append(entry)
        if p["id"] == places_cfg.get("ai_place", places[0]["id"]):
            primary = (p, entry)

    # aggiorna e salva lo storico solo dopo aver registrato; ricalcola per la tabella
    scores, weights = store.scores_and_weights(now)
    store.save(now, scores, weights)
    reliability = history.reliability_table(scores, weights)

    # ---------------------------------------------------------------- AI (max 1 per ciclo)
    ai_block = {"status": "disattivata"}
    ai_cfg = cfg.get("ai", {})
    if ai_cfg.get("enabled", True) and primary and primary[1]["consensus"]:
        p, entry = primary
        prev = state.get("ai_last")
        if prev and now - prev["t"] < ai_cfg.get("min_interval_min", 60) * 60:
            ai_block = {**prev["block"], "reused": True}
            log(f"[ AI ] riuso verdetto di {(now - prev['t']) // 60} min fa (intervallo minimo)")
        else:
            ai_input = ai_mod.build_input(p, now, entry["consensus"], entry["observed"], reliability, status)
            images = []
            rv = glob.get("rainviewer")
            if rv and rv.ok:
                im = ai_images.radar_image(p, rv.payload)
                if im:
                    images.append(ai_mod.encode_image(im))
            sat = glob.get("eumetsat")
            if sat and sat.ok:
                im = ai_images.satellite_image(p, sat.payload)
                if im:
                    images.append(ai_mod.encode_image(im))
            prov = providers if providers is not None else ai_mod.default_providers(env)
            res = ai_mod.run_ai(ai_input, images, prov, state, now)
            if res["status"] == "ok":
                res["crosscheck"] = ai_mod.crosscheck(res["result"], entry["consensus"])
            res["generated"] = iso_utc(now)
            res["input_hash"] = _hash(ai_input)
            ai_block = res
            if res["status"] == "ok":
                state["ai_last"] = {"t": now, "block": res}
            log(f"[ AI ] {res['status']} provider={res.get('provider')} model={res.get('model')}"
                + ("" if res["status"] == "ok" else f" {res.get('errors')} tentativi={res.get('attempts')}"))
    elif not (primary and primary[1]["consensus"]):
        ai_block = {"status": "non_eseguita", "errors": ["nessuna previsione disponibile"]}

    if primary:
        ai_block["place"] = primary[0]["id"]          # la valutazione AI vale solo per questo luogo
    if ai_block.get("status") != "ok" and state.get("ai_last"):
        ai_block["last_ok"] = iso_utc(state["ai_last"]["t"])   # "ultimo dato buono" se l'AI ora non risponde

    # ---------------------------------------------------------------- uscita
    any_forecast = any(e["consensus"] for e in place_out)
    maps_out = {k: (glob[k].payload if k in glob and glob[k].ok else None) for k in ("rainviewer", "dpc_radar", "eumetsat")}
    doc = {
        "meta": {"schema": SCHEMA, "generated": iso_utc(now), "generated_local": iso_local(now),
                 "generated_ts": now, "synthetic": synthetic,
                 "stale_after_min": cfg.get("stale_after_min", 90)},
        "places": place_out, "maps": maps_out, "reliability": reliability,
        "ai": ai_block, "status": status,
        "attribution": ["Open-Meteo.com (CC BY 4.0)", "MET Norway (CC BY 4.0)", "NOAA aviationweather.gov",
                        "RainViewer", "Radar-DPC (CC BY-SA 4.0)", "© EUMETSAT"],
    }
    write_json_atomic(data_dir / "status.json", {"generated": iso_utc(now), "generated_ts": now,
                                                  "synthetic": synthetic, "any_forecast": any_forecast,
                                                  "status": status, "ai": {k: ai_block.get(k) for k in
                                                  ("status", "provider", "model", "errors", "attempts")}})
    write_json_atomic(data_dir / "state.json", state, compact=False)
    if any_forecast:
        write_json_atomic(data_dir / "latest.json", doc)
        log(f"[DONE] latest.json scritto ({(data_dir / 'latest.json').stat().st_size // 1024} KB)")
    else:
        log("[DONE] NESSUNA previsione disponibile: latest.json NON sovrascritto")
    doc["_any_forecast"] = any_forecast
    return doc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="data")
    ap.add_argument("--places", default="config/places.json")
    ap.add_argument("--sources", default="config/sources.json")
    ap.add_argument("--endpoints", help="JSON con base URL alternative (SOLO test: marca l'output come sintetico)")
    a = ap.parse_args(argv)
    cfg = json.loads(Path(a.sources).read_text(encoding="utf-8"))
    places = json.loads(Path(a.places).read_text(encoding="utf-8"))
    endpoints = json.loads(Path(a.endpoints).read_text(encoding="utf-8")) if a.endpoints else {}
    doc = run_cycle(cfg, places, os.environ, Path(a.data_dir), endpoints=endpoints,
                    synthetic=bool(a.endpoints))
    return 0 if doc["_any_forecast"] else 3


if __name__ == "__main__":
    sys.exit(main())
