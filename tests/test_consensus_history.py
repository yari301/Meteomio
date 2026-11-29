"""Consenso statistico, divergenze, storico, pesi. Input SINTETICI."""
import pytest

from collector import consensus as C
from collector import history as H
from collector.sources import metno, openmeteo
from collector.sources.base import Forecast
from tests import synth
from tests.synth import NOW


def _fc(model):
    return openmeteo.parse_hourly(synth.openmeteo_forecast(model), model, model)


def all_fcs():
    f = {m: _fc(m) for m in synth.MODEL_PROFILE}
    f["metno"] = metno.parse(synth.metno_compact())
    return f


def test_weighted_median_basic_and_weights():
    assert C.weighted_median([(1, 1), (2, 1), (10, 1)]) == 2
    assert C.weighted_median([(1, 1), (3, 1)]) == 2                    # pareggio: media dei centrali
    assert C.weighted_median([(1, 1), (2, 1), (10, 5)]) == 10          # un peso alto sposta la mediana
    assert C.weighted_median([(5, 0), (7, 1)]) == 7                    # peso 0 ignorato
    with pytest.raises(ValueError):
        C.weighted_median([])


def test_aggregate_coverage_excludes_short_horizon_model_from_7d():
    d2 = _fc("icon_d2")  # solo 48 h
    a3 = C.aggregate(d2, NOW - NOW % 3600, NOW - NOW % 3600 + 3 * 3600)
    a7 = C.aggregate(d2, NOW - NOW % 3600, NOW - NOW % 3600 + 7 * 86400)
    assert a3["temp_mean"] is not None
    assert a7["temp_mean"] is None and a7["precip_sum"] is None


def test_consensus_windows_and_n_sources():
    cons = C.build_consensus(all_fcs(), NOW)
    w3, w7 = cons["windows"]["3h"], cons["windows"]["7d"]
    assert w3["n_sources"] == 5
    # 7 giorni: solo chi copre >=90% della finestra (ECMWF e GFS); ICON-D2 48 h, ICON-EU 120 h, MET ~114 h
    assert sorted(w7["vars"]["temp_mean"]["by_source"]) == ["ecmwf_ifs025", "gfs_global"]
    assert "icon_d2" not in cons["windows"]["72h"]["vars"]["temp_mean"]["by_source"]
    assert len(cons["daily"]) == 7 and cons["hourly"]["t"][0] == NOW - NOW % 3600
    assert cons["minutely"] is None                    # nessuna fonte ha minutely_15 in questo set


def test_divergence_temperature_and_rain_detected():
    cons = C.build_consensus(all_fcs(), NOW)
    texts = " | ".join(d["text"] for d in cons["divergences"])
    assert "temperatura media" in texts                # gfs_global +5 °C
    w24 = cons["windows"]["24h"]["rain"]
    assert w24["divergent"] and "icon_d2" in w24["yes"] and "gfs_global" in w24["no"]
    assert any(d["var"] == "rain" for d in cons["divergences"])


def test_rain_borderline_values_do_not_create_divergence():
    base = {m: _fc(m) for m in ("icon_d2", "icon_eu")}
    f = _fc("ecmwf_ifs025")
    # 0.8 mm totali nelle 24h: sotto la soglia di 1.0 ma oltre metà soglia => "di confine", non "no"
    f.vars["precip"] = [0.0] * len(f.vars["precip"])
    f.vars["precip"][14] = 0.8
    blk = C._rain_block("24h", {"a": 0.8, "b": 1.2}, {})
    assert blk["borderline"] == ["a"] and blk["yes"] == ["b"] and not blk["divergent"]
    blk2 = C._rain_block("24h", {"a": 0.0, "b": 1.2}, {})
    assert blk2["divergent"]
    assert base and f


def test_single_dissenting_model_is_flagged():
    cons = C.build_consensus(all_fcs(), NOW)
    r = cons["windows"]["24h"]["rain"]
    assert r["no"] == ["gfs_global"] and r["divergent"] and r["minority_frac"] == 0.2
    d = [x for x in cons["divergences"] if x["var"] == "rain" and x["window"] == "24h"][0]
    assert d["severity"] == 2 and "gfs_global" in d["text"]


def test_no_divergence_when_models_agree():
    f = {m: _fc(m) for m in ("icon_d2", "icon_eu")}
    cons = C.build_consensus(f, NOW)
    assert not any(d["var"] == "temp_mean" for d in cons["divergences"])
    assert cons["windows"]["24h"]["agreement"] > 0.7


def test_weights_move_consensus_toward_trusted_source():
    f = {m: _fc(m) for m in ("icon_d2", "gfs_global", "ecmwf_ifs025")}
    plain = C.build_consensus(f, NOW)["windows"]["24h"]["vars"]["temp_mean"]["c"]
    heavy = C.build_consensus(f, NOW, weight_fn=lambda s, w: 10.0 if s == "gfs_global" else 1.0)
    assert heavy["windows"]["24h"]["vars"]["temp_mean"]["c"] > plain


def test_minutely_consensus_from_models_with_native_15min():
    f = {"icon_d2": openmeteo.parse_hourly(synth.openmeteo_forecast("icon_d2", True), "icon_d2", "x")}
    f["icon_d2"].meta["minutely_15"] = openmeteo.parse_minutely(synth.openmeteo_forecast("icon_d2", True), "icon_d2")
    m = C.minutely_consensus(f, NOW)
    assert m and len(m["c"]) == 24 and m["c"][8] == 0.3


# ------------------------------------------------------------------ storico
def _obs(t, temp, rain=False, place="desio"):
    return {"place": place, "t": t, "temp": temp, "wind": 5.0, "gust": None, "rain": rain, "kind": "observed_metar"}


def _frow(src, target, h, temp, precip=0.0, place="desio"):
    return {"src": src, "place": place, "slot": 0, "issued": target - h * 3600, "h": h, "target": target,
            "temp": temp, "wind": 5.0, "gust": None, "precip": precip}


def test_scores_mae_bias_and_rain_confusion():
    now = NOW
    obs, fr = [], []
    for k in range(40):
        t = now - (k + 2) * 3600
        raining = k % 4 == 0
        obs.append(_obs(t, 10.0, raining))
        fr.append(_frow("good", t, 6, 10.5, 1.0 if raining else 0.0))
        fr.append(_frow("bad", t, 6, 14.0, 0.0))
    sc = H.compute_scores(fr, obs, now)
    g, b = sc["good"]["short"], sc["bad"]["short"]
    assert g["n"] == 40 and g["mae_temp"] == 0.5 and g["bias_temp"] == 0.5 and g["rain"]["bal_acc"] == 1.0
    assert b["mae_temp"] == 4.0 and b["rain"]["tp"] == 0 and b["rain"]["bal_acc"] == 0.5


def test_unknown_rain_is_not_scored_as_dry():
    now = NOW
    obs = [{**_obs(now - 7200, 10.0), "rain": None}]
    fr = [_frow("a", now - 7200, 6, 10.0, 2.0)]
    sc = H.compute_scores(fr, obs, now)
    r = sc["a"]["short"]["rain"]
    assert (r["tp"], r["fn"], r["fp"], r["tn"]) == (0, 0, 0, 0)


def test_forecast_after_now_or_without_obs_not_scored():
    now = NOW
    fr = [_frow("a", now + 3600, 3, 10.0), _frow("a", now - 3 * 86400, 3, 10.0)]
    obs = [_obs(now - 99999, 10.0)]
    assert H.compute_scores(fr, obs, now) == {}


def test_weights_equal_until_enough_data_then_reward_accuracy():
    few = {"a": {"short": {"n": 5, "mae_temp": 0.5, "mae_wind": 2, "rain": {"bal_acc": 0.9}}},
           "b": {"short": {"n": 5, "mae_temp": 3.0, "mae_wind": 6, "rain": {"bal_acc": 0.5}}}}
    assert H.weights_from_scores(few)["short"] == {}
    many = {k: {"short": {**v["short"], "n": 200}} for k, v in few.items()}
    w = H.weights_from_scores(many)["short"]
    assert w["a"] > 1 > w["b"] and H.W_MIN <= w["b"] and w["a"] <= H.W_MAX
    # bootstrap/uguali: Weights ricade su 1.0 quando non c'è nulla
    assert H.Weights({}, {})("a", "3h") == 1.0 and H.Weights(w and {"short": w}, {})("a", "3h") == w["a"]


def test_log_forecasts_once_per_slot_and_pruning():
    rows = []
    fcs = {"ecmwf_ifs025": _fc("ecmwf_ifs025")}  # copre tutti gli orizzonti; ICON-D2 (48 h) ne coprirebbe 4
    n1 = H.log_forecasts(rows, fcs, "desio", NOW)
    n2 = H.log_forecasts(rows, fcs, "desio", NOW)
    assert n1 == len(H.HORIZONS) and n2 == 0
    old = [{"target": NOW - 61 * 86400}, {"target": NOW - 59 * 86400}]
    assert len(H.prune(old, NOW, "target")) == 1


def test_history_store_roundtrip(tmp_path):
    s = H.HistoryStore(tmp_path)
    s.update({"icon_d2": _fc("icon_d2")}, "desio", {"t": NOW, "temp": 9.0, "raining": False, "kind": "observed_metar"}, NOW)
    sc, w = s.scores_and_weights(NOW)
    s.save(NOW, sc, w)
    s2 = H.HistoryStore(tmp_path)
    assert len(s2.forecasts) == len(s.forecasts) > 0 and len(s2.obs) == 1
    assert (tmp_path / "weights.json").exists()
