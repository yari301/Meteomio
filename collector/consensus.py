"""Consenso statistico tra fonti. Nessuna AI: solo mediana pesata, dispersione, accordo.

Finestre: 3h, 24h, 72h, 7d dall'inizio dell'ora corrente (+ 7 finestre giornaliere
locali). Una fonte entra in una finestra solo se copre almeno `MIN_COVERAGE` di essa
con valori non nulli (es. ICON-D2 non entra nel 7d: copre solo ~48 h).
"""
from __future__ import annotations

import math
from datetime import timedelta

from .sources.base import Forecast
from .util import TZ, local_date, local_midnight_ts, num, rnd

MIN_COVERAGE = 0.9
HOUR = 3600

WINDOWS = [("3h", 3 * HOUR), ("24h", 24 * HOUR), ("72h", 72 * HOUR), ("7d", 7 * 24 * HOUR)]

# soglia "ha piovuto/pioverà" sul totale della finestra (mm)
RAIN_MM = {"3h": 0.2, "24h": 1.0, "72h": 2.0, "7d": 3.0, "day": 1.0}
SNOW_CM = 0.5

# variabile aggregata -> (tolleranza normale, soglia di divergenza)
TOL = {
    "temp_mean": (2.0, 4.0), "temp_min": (2.0, 4.0), "temp_max": (2.0, 4.0),
    "wind_max": (10.0, 20.0), "gust_max": (15.0, 30.0),
    "cloud_mean": (20.0, 40.0), "pres_mean": (2.0, 5.0),
    "fzl_mean": (200.0, 400.0), "cape_max": (200.0, 500.0), "uv_max": (1.0, 2.0),
    "pop_max": (20.0, 40.0),
}
# precipitazione e neve: divergenza = max-min > max(soglia assoluta, 50% della mediana)
ABS_DIV = {"precip_sum": {"3h": 1.0, "24h": 3.0, "72h": 6.0, "7d": 12.0, "day": 3.0},
           "snow_sum": {"3h": 1.0, "24h": 3.0, "72h": 6.0, "7d": 12.0, "day": 3.0}}


# --------------------------------------------------------------------------- statistiche

def weighted_median(pairs: list[tuple[float, float]]) -> float:
    """pairs = [(valore, peso)]. Mediana pesata; sui pareggi media dei due centrali."""
    pairs = sorted((v, w) for v, w in pairs if w > 0)
    if not pairs:
        raise ValueError("nessun valore")
    total = sum(w for _, w in pairs)
    half = total / 2
    cum = 0.0
    for i, (v, w) in enumerate(pairs):
        cum += w
        if math.isclose(cum, half, rel_tol=1e-9):
            return (v + pairs[i + 1][0]) / 2 if i + 1 < len(pairs) else v
        if cum > half:
            return v
    return pairs[-1][0]


def weighted_std(pairs: list[tuple[float, float]]) -> float:
    total = sum(w for _, w in pairs)
    if total <= 0 or len(pairs) < 2:
        return 0.0
    mean = sum(v * w for v, w in pairs) / total
    return math.sqrt(sum(w * (v - mean) ** 2 for v, w in pairs) / total)


# --------------------------------------------------------------------------- aggregazione

def _overlap(t: int, step: int, start: int, end: int) -> int:
    return max(0, min(t + step, end) - max(t, start))


def aggregate(fc: Forecast, start: int, end: int, min_cov: float = MIN_COVERAGE) -> dict:
    """Aggrega una previsione su [start, end). Ritorna dict nome->valore|None."""
    span = end - start
    idx = [i for i, (t, s) in enumerate(zip(fc.time, fc.step_s)) if _overlap(t, s, start, end) > 0]

    def series(name):
        arr = fc.vars.get(name)
        if arr is None:
            return []
        return [(i, arr[i]) for i in idx if arr[i] is not None]

    def cov(pts):
        covered = sum(_overlap(fc.time[i], fc.step_s[i], start, end) for i, _ in pts)
        return covered / span if span else 0.0

    def mean(name):
        pts = series(name)
        if not pts or cov(pts) < min_cov:
            return None
        wsum = sum(_overlap(fc.time[i], fc.step_s[i], start, end) for i, _ in pts)
        return sum(v * _overlap(fc.time[i], fc.step_s[i], start, end) for i, v in pts) / wsum

    def vmax(name):
        pts = series(name)
        return max(v for _, v in pts) if pts and cov(pts) >= min_cov else None

    def vmin(name):
        pts = series(name)
        return min(v for _, v in pts) if pts and cov(pts) >= min_cov else None

    def total(name):
        pts = series(name)
        if not pts or cov(pts) < min_cov:
            return None
        return sum(v * _overlap(fc.time[i], fc.step_s[i], start, end) / fc.step_s[i] for i, v in pts)

    return {
        "temp_mean": mean("temp"), "temp_min": vmin("temp"), "temp_max": vmax("temp"),
        "precip_sum": total("precip"), "snow_sum": total("snow"),
        "wind_max": vmax("wind"), "gust_max": vmax("gust"),
        "cloud_mean": mean("cloud"), "pres_mean": mean("pres"), "fzl_mean": mean("fzl"),
        "cape_max": vmax("cape"), "uv_max": vmax("uv"), "pop_max": vmax("pop"),
    }


# --------------------------------------------------------------------------- consenso

def _stat_block(var: str, window_key: str, by_src: dict[str, float], weights: dict[str, float]) -> dict | None:
    vals = {s: v for s, v in by_src.items() if v is not None}
    if not vals:
        return None
    pairs = [(v, weights.get(s, 1.0)) for s, v in vals.items()]
    cons = weighted_median(pairs)
    lo, hi = min(vals.values()), max(vals.values())
    spread = hi - lo
    if var in ABS_DIV:
        floor = ABS_DIV[var][window_key]
        thr = max(floor, 0.5 * abs(cons))
        agreement = max(0.0, 1 - spread / (2 * thr)) if thr else 1.0
        divergent = len(vals) >= 2 and spread > thr
    else:
        tol, div = TOL[var]
        agreement = max(0.0, 1 - spread / (2 * tol)) if len(vals) >= 2 else None
        divergent = len(vals) >= 2 and spread > div
    return {"c": rnd(cons, 1), "lo": rnd(lo, 1), "hi": rnd(hi, 1), "spread": rnd(spread, 1),
            "std": rnd(weighted_std(pairs), 2), "n": len(vals),
            "agreement": None if agreement is None else round(agreement, 2),
            "divergent": bool(divergent), "by_source": {s: rnd(v, 1) for s, v in vals.items()}}


def _rain_block(window_key: str, by_src: dict[str, float], weights: dict[str, float],
                snow_by_src: dict[str, float] | None = None) -> dict | None:
    vals = {s: v for s, v in by_src.items() if v is not None}
    if not vals:
        return None
    thr = RAIN_MM[window_key]
    # Fascia di confine [0.5·soglia, soglia): né sì né no, per non gridare alla divergenza
    # quando un modello dà 0.9 mm e un altro 1.1 mm con soglia 1 mm.
    yes = sorted(s for s, v in vals.items() if v >= thr)
    no = sorted(s for s, v in vals.items() if v < 0.5 * thr)
    borderline = sorted(s for s, v in vals.items() if 0.5 * thr <= v < thr)
    wy = sum(weights.get(s, 1.0) for s in yes)
    wt = sum(weights.get(s, 1.0) for s in vals)
    decided = len(yes) + len(no)
    minority = (min(len(yes), len(no)) / decided) if decided else 0.0
    block = {"threshold_mm": thr, "yes": yes, "no": no, "borderline": borderline, "n": len(vals),
             "frac_yes": round(len(yes) / len(vals), 2),
             "weighted_frac_yes": round(wy / wt, 2) if wt else None,
             "minority_frac": round(minority, 2),
             # basta UN dissenso netto: è il caso "un modello dà pioggia e gli altri no"
             "divergent": bool(yes and no)}
    if snow_by_src:
        sv = {s: v for s, v in snow_by_src.items() if v is not None}
        if sv:
            block["snow_yes"] = sorted(s for s, v in sv.items() if v >= SNOW_CM)
            block["snow_n"] = len(sv)
    return block


def consensus_window(forecasts: dict[str, Forecast], start: int, end: int, window_key: str,
                     weights: dict[str, float]) -> dict:
    aggs = {sid: aggregate(fc, start, end) for sid, fc in forecasts.items()}
    out: dict = {"start": start, "end": end, "vars": {}, "n_sources": 0}
    used = set()
    for var in ("temp_mean", "temp_min", "temp_max", "wind_max", "gust_max", "cloud_mean",
                "pres_mean", "fzl_mean", "cape_max", "uv_max", "pop_max", "precip_sum", "snow_sum"):
        by_src = {sid: a[var] for sid, a in aggs.items()}
        blk = _stat_block(var, window_key if window_key in RAIN_MM else "day", by_src, weights)
        if blk:
            out["vars"][var] = blk
            used.update(blk["by_source"])
    rk = window_key if window_key in RAIN_MM else "day"
    out["rain"] = _rain_block(rk, {s: a["precip_sum"] for s, a in aggs.items()}, weights,
                              {s: a["snow_sum"] for s, a in aggs.items()})
    if out["rain"]:
        used.update(out["rain"]["yes"] + out["rain"]["no"])
    out["n_sources"] = len(used)
    ag = [out["vars"][v]["agreement"] for v in ("temp_mean", "gust_max", "cloud_mean")
          if v in out["vars"] and out["vars"][v]["agreement"] is not None]
    if out["rain"] and out["rain"]["n"] >= 2:
        ag.append(1 - 2 * min(len(out["rain"]["yes"]), len(out["rain"]["no"])) / out["rain"]["n"])
    out["agreement"] = round(sum(ag) / len(ag), 2) if ag else None
    return out


def describe_divergences(windows: dict, daily: list[dict]) -> list[dict]:
    items = []
    names = {"temp_mean": "temperatura media", "temp_max": "temperatura massima",
             "temp_min": "temperatura minima", "wind_max": "vento massimo",
             "gust_max": "raffiche", "cloud_mean": "nuvolosità", "precip_sum": "pioggia totale",
             "snow_sum": "neve", "fzl_mean": "zero termico", "cape_max": "CAPE",
             "pres_mean": "pressione", "uv_max": "UV", "pop_max": "prob. pioggia"}
    units = {"temp_mean": "°C", "temp_max": "°C", "temp_min": "°C", "wind_max": "km/h",
             "gust_max": "km/h", "cloud_mean": "%", "precip_sum": "mm", "snow_sum": "cm",
             "fzl_mean": "m", "cape_max": "J/kg", "pres_mean": "hPa", "uv_max": "", "pop_max": "%"}
    for wk, w in windows.items():
        r = w.get("rain")
        if r and r["divergent"]:
            items.append({"window": wk, "var": "rain", "severity": 3 if r["minority_frac"] >= 0.25 else 2,
                          "text": f"{wk}: pioggia ≥{r['threshold_mm']} mm prevista da "
                                  f"{', '.join(r['yes'])}; non prevista da {', '.join(r['no'])}"})
        for var, blk in w["vars"].items():
            if blk["divergent"] and var not in ("precip_sum",):
                sev = 2 if var in ("gust_max", "wind_max", "snow_sum", "temp_mean") else 1
                items.append({"window": wk, "var": var, "severity": sev,
                              "text": f"{wk}: {names.get(var, var)} da {blk['lo']} a {blk['hi']} {units.get(var, '')} "
                                      f"tra le fonti"})
            elif blk["divergent"] and var == "precip_sum" and not (r and r["divergent"]):
                items.append({"window": wk, "var": var, "severity": 2,
                              "text": f"{wk}: pioggia totale da {blk['lo']} a {blk['hi']} mm tra le fonti"})
    items.sort(key=lambda x: -x["severity"])
    return items


# --------------------------------------------------------------------------- serie

def hourly_consensus(forecasts: dict[str, Forecast], start: int, hours: int,
                     weights: dict[str, float], by_source_hours: int = 48) -> dict:
    grid = [start + k * HOUR for k in range(hours)]
    index: dict[str, dict[int, int]] = {}
    for sid, fc in forecasts.items():
        index[sid] = {t: i for i, (t, s) in enumerate(zip(fc.time, fc.step_s)) if s == HOUR}
    res: dict = {"t": grid, "n": []}
    for var in ("temp", "precip", "wind", "gust", "cloud", "fzl", "snow"):
        res[var] = {"c": [], "lo": [], "hi": []}
    by_source: dict = {"temp": {}, "precip": {}}
    for k, t in enumerate(grid):
        nmax = 0
        for var in ("temp", "precip", "wind", "gust", "cloud", "fzl", "snow"):
            pairs, vals = [], []
            for sid, fc in forecasts.items():
                i = index[sid].get(t)
                if i is None:
                    continue
                v = fc.vars[var][i]
                if v is None:
                    continue
                pairs.append((v, weights.get(sid, 1.0)))
                vals.append(v)
            if pairs:
                res[var]["c"].append(rnd(weighted_median(pairs), 1))
                res[var]["lo"].append(rnd(min(vals), 1))
                res[var]["hi"].append(rnd(max(vals), 1))
                if var == "temp":
                    nmax = len(pairs)
            else:
                for key in ("c", "lo", "hi"):
                    res[var][key].append(None)
        res["n"].append(nmax)
        if k < by_source_hours:
            for var in ("temp", "precip"):
                for sid, fc in forecasts.items():
                    i = index[sid].get(t)
                    by_source[var].setdefault(sid, []).append(
                        rnd(fc.vars[var][i], 1) if i is not None else None)
    res["by_source"] = by_source
    return res


def minutely_consensus(forecasts: dict[str, Forecast], now: int, steps: int = 24) -> dict | None:
    """Pioggia a 15 minuti: media tra i modelli con minutely_15 nativo."""
    start = now - now % 900
    grid = [start + k * 900 for k in range(steps)]
    series = {}
    for sid, fc in forecasts.items():
        mm = fc.meta.get("minutely_15")
        if not mm:
            continue
        m = dict(zip(mm["time"], mm["precip"]))
        series[sid] = [m.get(t) for t in grid]
    if not series:
        return None
    c = []
    for k in range(steps):
        vals = [s[k] for s in series.values() if s[k] is not None]
        c.append(rnd(sum(vals) / len(vals), 2) if vals else None)
    return {"t": grid, "c": c, "by_source": {s: [rnd(x, 2) for x in v] for s, v in series.items()}}


# --------------------------------------------------------------------------- insieme

def build_consensus(forecasts: dict[str, Forecast], now: int, weight_fn=None,
                    hourly_hours: int = 168) -> dict:
    """weight_fn(source_id, window_key) -> peso (default 1)."""
    if weight_fn is None:
        def weight_fn(_s, _w):  # noqa: E306
            return 1.0
    start = now - now % HOUR
    windows = {}
    for wk, span in WINDOWS:
        w = {sid: weight_fn(sid, wk) for sid in forecasts}
        windows[wk] = consensus_window(forecasts, start, start + span, wk, w)
    daily = []
    d0 = local_date(now)
    for k in range(7):
        d = d0 + timedelta(days=k)
        s = local_midnight_ts(d)
        e = local_midnight_ts(d + timedelta(days=1))
        s_eff = max(s, start)
        if e - s_eff < 6 * HOUR and k == 0:
            pass  # resto della giornata troppo corto: comunque lo mostriamo
        w = {sid: weight_fn(sid, "24h" if k == 0 else "72h" if k < 3 else "7d") for sid in forecasts}
        cw = consensus_window(forecasts, s_eff, e, "day", w)
        cw["date"] = d.isoformat()
        daily.append(cw)
    w24 = {sid: weight_fn(sid, "24h") for sid in forecasts}
    out = {
        "start": start, "windows": windows, "daily": daily,
        "hourly": hourly_consensus(forecasts, start, hourly_hours, w24),
        "minutely": minutely_consensus(forecasts, now),
        "sources": sorted(forecasts),
        "divergences": describe_divergences(windows, daily),
    }
    return out
