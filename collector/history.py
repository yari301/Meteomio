"""Storico a rotazione, verifica contro le osservazioni e pesi per fonte.

Persistenza (sul branch `data`, file JSONL piccoli):
- forecast_log.jsonl: previsioni salvate 4 volte al giorno a orizzonti fissi
- obs_log.jsonl:      osservazioni reali (METAR/ARPA) a ogni ciclo
- weights.json:       punteggi e pesi ricalcolati a ogni ciclo (finestra mobile 30 giorni)
Rotazione: righe più vecchie di 60 giorni vengono eliminate.

Limiti noti (dichiarati anche nel README):
- "ha piovuto sì/no" usa il tempo presente del METAR (istante) contro la pioggia oraria
  prevista: è una misura grossolana.
- Con orizzonte > 72 h non verifichiamo nulla (il log si ferma a 72 h).
"""
from __future__ import annotations

import math
from pathlib import Path

from .sources.base import Forecast
from .util import TZ, read_json, read_jsonl, write_json_atomic, write_jsonl_atomic

HOUR = 3600
DAY = 86400
HORIZONS = (3, 6, 12, 24, 48, 72)
RETENTION_DAYS = 60
SCORE_WINDOW_DAYS = 30
RAIN_HOURLY_MM = 0.1
OBS_TOLERANCE_S = 1800
MIN_N = 30      # campioni minimi per fidarsi dei dati live
SHRINK_K = 50   # più alto = pesi più prudenti
W_MIN, W_MAX = 0.3, 3.0

BUCKETS = ("short", "mid", "long")


def bucket_for_horizon(h: int) -> str:
    return "short" if h <= 6 else "mid" if h <= 24 else "long"


def bucket_for_window(window_key: str) -> str:
    return {"3h": "short", "24h": "mid"}.get(window_key, "long")


# --------------------------------------------------------------------------- logging

def issue_slot(now: int) -> int:
    """Inizio dello slot di emissione (00/06/12/18 locali) a cui appartiene `now`."""
    from datetime import datetime
    d = datetime.fromtimestamp(now, tz=TZ)
    slot = d.replace(hour=(d.hour // 6) * 6, minute=0, second=0, microsecond=0)
    return int(slot.timestamp())


def log_forecasts(rows: list[dict], forecasts: dict[str, Forecast], place_id: str, now: int) -> int:
    """Aggiunge le previsioni dello slot corrente se non già presenti. Ritorna righe aggiunte."""
    slot = issue_slot(now)
    seen = {(r["src"], r["place"], r["slot"]) for r in rows if r.get("slot") == slot}
    start = now - now % HOUR
    added = 0
    for sid, fc in forecasts.items():
        if (sid, place_id, slot) in seen:
            continue
        idx = {t: i for i, (t, s) in enumerate(zip(fc.time, fc.step_s)) if s == HOUR}
        for h in HORIZONS:
            i = idx.get(start + h * HOUR)
            if i is None:
                continue
            row = {"src": sid, "place": place_id, "slot": slot, "issued": start, "h": h,
                   "target": start + h * HOUR,
                   "temp": fc.vars["temp"][i], "wind": fc.vars["wind"][i],
                   "gust": fc.vars["gust"][i], "precip": fc.vars["precip"][i]}
            if all(row[k] is None for k in ("temp", "wind", "gust", "precip")):
                continue
            rows.append(row)
            added += 1
    return added


def log_observation(rows: list[dict], place_id: str, obs: dict | None) -> bool:
    """obs = osservazione combinata (t, temp, wind, gust, raining). Una riga per istante."""
    if not obs or obs.get("t") is None or obs.get("temp") is None:
        return False
    if any(r["place"] == place_id and r["t"] == obs["t"] for r in rows[-200:]):
        return False
    raining = obs.get("raining")  # None = sconosciuto (es. ARPA senza pluviometro): non verificabile
    rows.append({"place": place_id, "t": int(obs["t"]), "temp": obs.get("temp"),
                 "wind": obs.get("wind"), "gust": obs.get("gust"),
                 "rain": None if raining is None else bool(raining), "kind": obs.get("kind")})
    return True


def prune(rows: list[dict], now: int, key: str) -> list[dict]:
    cutoff = now - RETENTION_DAYS * DAY
    return [r for r in rows if r.get(key, 0) >= cutoff]


# --------------------------------------------------------------------------- punteggi

def _match_obs(obs_rows: list[dict]):
    by_place: dict[str, list[dict]] = {}
    for r in obs_rows:
        by_place.setdefault(r["place"], []).append(r)
    for v in by_place.values():
        v.sort(key=lambda r: r["t"])
    return by_place


def _nearest(sorted_obs: list[dict], t: int) -> dict | None:
    lo, hi = 0, len(sorted_obs) - 1
    best = None
    while lo <= hi:
        mid = (lo + hi) // 2
        if sorted_obs[mid]["t"] < t:
            lo = mid + 1
        else:
            hi = mid - 1
    for i in (lo - 1, lo):
        if 0 <= i < len(sorted_obs):
            d = abs(sorted_obs[i]["t"] - t)
            if d <= OBS_TOLERANCE_S and (best is None or d < best[0]):
                best = (d, sorted_obs[i])
    return best[1] if best else None


def compute_scores(forecast_rows: list[dict], obs_rows: list[dict], now: int,
                   window_days: int = SCORE_WINDOW_DAYS) -> dict:
    """{src: {bucket: {n, mae_temp, bias_temp, mae_wind, rain:{tp,fn,fp,tn,bal_acc}}}}."""
    cutoff = now - window_days * DAY
    obs_by_place = _match_obs(obs_rows)
    acc: dict = {}
    for r in forecast_rows:
        if r["target"] > now or r["target"] < cutoff:
            continue
        obs = _nearest(obs_by_place.get(r["place"], []), r["target"])
        if obs is None:
            continue
        a = acc.setdefault(r["src"], {}).setdefault(bucket_for_horizon(r["h"]), {
            "n": 0, "te": [], "we": [], "tp": 0, "fn": 0, "fp": 0, "tn": 0})
        a["n"] += 1
        if r.get("temp") is not None and obs.get("temp") is not None:
            a["te"].append(r["temp"] - obs["temp"])
        if r.get("wind") is not None and obs.get("wind") is not None:
            a["we"].append(abs(r["wind"] - obs["wind"]))
        if r.get("precip") is not None and obs.get("rain") is not None:
            f, o = r["precip"] >= RAIN_HOURLY_MM, bool(obs.get("rain"))
            a["tp" if f and o else "fn" if o else "fp" if f else "tn"] += 1
    out: dict = {}
    for sid, bks in acc.items():
        for b, a in bks.items():
            pos, neg = a["tp"] + a["fn"], a["fp"] + a["tn"]
            tpr = a["tp"] / pos if pos else None
            tnr = a["tn"] / neg if neg else None
            parts = [x for x in (tpr, tnr) if x is not None]
            out.setdefault(sid, {})[b] = {
                "n": a["n"],
                "mae_temp": round(sum(abs(e) for e in a["te"]) / len(a["te"]), 2) if a["te"] else None,
                "bias_temp": round(sum(a["te"]) / len(a["te"]), 2) if a["te"] else None,
                "mae_wind": round(sum(a["we"]) / len(a["we"]), 2) if a["we"] else None,
                "rain": {"tp": a["tp"], "fn": a["fn"], "fp": a["fp"], "tn": a["tn"],
                         "bal_acc": round(sum(parts) / len(parts), 3) if parts else None},
            }
    return out


def weights_from_scores(scores: dict, min_n: int = MIN_N, shrink_k: int = SHRINK_K) -> dict:
    """{bucket: {src: peso}}. Fonti senza abbastanza dati restano a 1.0 (pesi uguali)."""
    result: dict = {b: {} for b in BUCKETS}
    for b in BUCKETS:
        rows = {sid: s[b] for sid, s in scores.items() if b in s and s[b]["n"] >= min_n}
        if len(rows) < 2:
            continue

        def skill(sid, key, off):
            v = rows[sid].get(key)
            return None if v is None else 1.0 / (v + off)

        comps = {"t": {s: skill(s, "mae_temp", 0.5) for s in rows},
                 "w": {s: skill(s, "mae_wind", 2.0) for s in rows},
                 "r": {s: (None if rows[s]["rain"]["bal_acc"] is None
                           else rows[s]["rain"]["bal_acc"] + 0.05) for s in rows}}
        exps = {"t": 0.4, "w": 0.3, "r": 0.3}
        means = {}
        for k, d in comps.items():
            vals = [v for v in d.values() if v is not None]
            means[k] = sum(vals) / len(vals) if vals else None
        for sid in rows:
            logsum, wsum = 0.0, 0.0
            for k, d in comps.items():
                if d[sid] is not None and means[k]:
                    logsum += exps[k] * math.log(d[sid] / means[k])
                    wsum += exps[k]
            raw = math.exp(logsum / wsum) if wsum else 1.0
            n = rows[sid]["n"]
            w = 1 + (raw - 1) * n / (n + shrink_k)
            result[b][sid] = round(min(W_MAX, max(W_MIN, w)), 3)
    return result


class Weights:
    """Callable weight_fn(source_id, window_key) per il consenso."""

    def __init__(self, live: dict | None = None, bootstrap: dict | None = None):
        self.live = live or {}
        self.bootstrap = bootstrap or {}

    def __call__(self, sid: str, window_key: str) -> float:
        b = bucket_for_window(window_key)
        if sid in self.live.get(b, {}):
            return self.live[b][sid]
        return self.bootstrap.get(b, {}).get(sid, 1.0)

    def origin(self, sid: str, window_key: str) -> str:
        b = bucket_for_window(window_key)
        if sid in self.live.get(b, {}):
            return "live"
        if sid in self.bootstrap.get(b, {}):
            return "bootstrap"
        return "uguali"


# --------------------------------------------------------------------------- orchestrazione

class HistoryStore:
    def __init__(self, directory: Path):
        self.dir = directory
        self.forecasts = read_jsonl(directory / "forecast_log.jsonl")
        self.obs = read_jsonl(directory / "obs_log.jsonl")
        self.bootstrap = read_json(directory / "bootstrap_weights.json", {}) or {}

    def update(self, forecasts: dict[str, Forecast], place_id: str, obs: dict | None, now: int) -> dict:
        added_f = log_forecasts(self.forecasts, forecasts, place_id, now)
        added_o = log_observation(self.obs, place_id, obs)
        self.forecasts = prune(self.forecasts, now, "target")
        self.obs = prune(self.obs, now, "t")
        return {"forecast_rows_added": added_f, "obs_rows_added": added_o,
                "forecast_rows": len(self.forecasts), "obs_rows": len(self.obs)}

    def scores_and_weights(self, now: int) -> tuple[dict, Weights]:
        scores = compute_scores(self.forecasts, self.obs, now)
        live = weights_from_scores(scores)
        return scores, Weights(live, self.bootstrap.get("weights"))

    def save(self, now: int, scores: dict, weights: Weights) -> None:
        write_jsonl_atomic(self.dir / "forecast_log.jsonl", self.forecasts)
        write_jsonl_atomic(self.dir / "obs_log.jsonl", self.obs)
        write_json_atomic(self.dir / "weights.json", {
            "generated": now, "window_days": SCORE_WINDOW_DAYS, "min_n": MIN_N,
            "scores": scores, "live_weights": weights.live})


def reliability_table(scores: dict, weights: Weights) -> list[dict]:
    """Classifica per la schermata "Affidabilità fonti" (orizzonte medio come riferimento)."""
    rows = []
    for sid, bks in scores.items():
        row = {"id": sid, "buckets": {}}
        for b, s in bks.items():
            row["buckets"][b] = {**s, "weight": weights(sid, {"short": "3h", "mid": "24h", "long": "72h"}[b]),
                                 "weight_origin": weights.origin(sid, {"short": "3h", "mid": "24h", "long": "72h"}[b])}
        mid = bks.get("mid") or bks.get("short") or bks.get("long")
        row["rank_key"] = mid["mae_temp"] if mid and mid["mae_temp"] is not None else 99
        rows.append(row)
    rows.sort(key=lambda r: r["rank_key"])
    return rows
