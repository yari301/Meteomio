"""Livello AI e ciclo completo (run_cycle) con server finto. Input SINTETICI."""
import copy
import json

import pytest

from collector import ai as A
from collector import run as R
from collector.ai import AIError, Provider
from tests.synth import NOW
from tests.test_consensus_history import all_fcs
from collector import consensus as C

PLACE = {"id": "desio", "label": "Desio (MB)", "lat": 45.62, "lon": 9.21, "elevation_m": 200,
         "metar": ["LIML", "LIMC", "LIME"]}


def make_input():
    cons = C.build_consensus(all_fcs(), NOW)
    status = [{"id": s, "ok": True, "role": "forecast", "error_kind": None} for s in cons["sources"]]
    return A.build_input(PLACE, NOW, cons, None, [], status), cons


def good_answer(inp, **over):
    src = inp["fonti_ok"][0]
    obj = {"incerto": False, "confidenza": 70,
           "verdetto": {"3h": "Asciutto.", "24h": "Pioggia possibile nel pomeriggio.", "72h": "Variabile.",
                        "7d": "incerto"},
           "probabilita": {k: {"3h": 10, "24h": 40, "72h": 30, "7d": None} for k in ("pioggia", "temporale", "neve")},
           "fonte_piu_credibile": {"id": src, "motivo": "Storico insufficiente. Nessuna preferenza netta."},
           "avvisi": ["GFS diverge dagli altri modelli."]}
    obj.update(over)
    return obj


class Fake(Provider):
    vision = False

    def __init__(self, name, behaviour, key="k"):
        super().__init__(key)
        self.name = name
        self.behaviour = behaviour
        self.calls = 0

    def generate(self, system, user, images=None):
        self.calls += 1
        if isinstance(self.behaviour, Exception):
            raise self.behaviour
        return (self.behaviour(user) if callable(self.behaviour) else self.behaviour), "fake-model"


# ------------------------------------------------------------------ validazione
def test_valid_answer_passes_and_input_has_no_coordinates():
    inp, _ = make_input()
    assert "lat" not in json.dumps(inp) and "45.62" not in json.dumps(inp)  # privacy verso i provider
    allowed = A.numbers_in(json.dumps(inp))
    assert A.validate(good_answer(inp), allowed, set(inp["fonti_ok"])) == []


def test_invented_number_is_rejected():
    inp, _ = make_input()
    allowed = A.numbers_in(json.dumps(inp))
    bad = good_answer(inp, avvisi=["Attesi 37 mm di pioggia."])
    errs = A.validate(bad, allowed, set(inp["fonti_ok"]))
    assert any("37" in e for e in errs)


def test_number_present_in_input_is_accepted():
    inp, cons = make_input()
    t = cons["windows"]["24h"]["vars"]["temp_mean"]["c"]
    ok = good_answer(inp, avvisi=[f"Temperatura attorno a {str(t).replace('.', ',')} gradi."])
    assert A.validate(ok, A.numbers_in(json.dumps(inp)), set(inp["fonti_ok"])) == []


@pytest.mark.parametrize("mut,frag", [
    ({"confidenza": 101}, "confidenza"),
    ({"confidenza": "alta"}, "confidenza"),
    ({"incerto": "no"}, "incerto"),
    ({"verdetto": {"3h": "x"}}, "verdetto"),
    ({"fonte_piu_credibile": {"id": "sconosciuta", "motivo": "x"}}, "sconosciuto"),
    ({"fonte_piu_credibile": {"id": None, "motivo": "Uno. Due. Tre."}}, "2 frasi"),
    ({"avvisi": ["a"] * 6}, "avvisi"),
    ({"extra": 1}, "non previste"),
    ({"probabilita": {"pioggia": {"3h": 120, "24h": 1, "72h": 1, "7d": 1}, "temporale": {}, "neve": {}}}, "probabilita"),
])
def test_schema_violations(mut, frag):
    inp, _ = make_input()
    errs = A.validate(good_answer(inp, **mut), A.numbers_in(json.dumps(inp)), set(inp["fonti_ok"]))
    assert errs and any(frag in e for e in errs)


def test_extract_json_handles_fences_and_noise():
    assert A.extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert A.extract_json('Ecco: {"a": 2} fine') == {"a": 2}
    with pytest.raises(ValueError):
        A.extract_json("nessun json")


def test_choose_gemini_models_prefers_lite_stable_and_skips_non_text():
    j = {"models": [
        {"name": "models/gemini-3-flash-preview", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemini-2.5-flash-lite", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemini-2.5-flash-image", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemini-live-flash", "supportedGenerationMethods": ["bidiGenerateContent"]},
        {"name": "models/embedding-001", "supportedGenerationMethods": ["embedContent"]},
    ]}
    assert A.choose_gemini_models(j, 3) == ["gemini-2.5-flash-lite", "gemini-2.5-flash", "gemini-3-flash-preview"]


# ------------------------------------------------------------------ orchestrazione provider
def test_fallback_to_next_provider_on_error_and_cooldown_on_429():
    inp, _ = make_input()
    p1 = Fake("gemini", AIError("quota", kind="rate_limit"))
    p2 = Fake("groq", lambda u: json.dumps(good_answer(inp)))
    state = {}
    r = A.run_ai(inp, [], [p1, p2], state, NOW)
    assert r["status"] == "ok" and r["provider"] == "groq" and p1.calls == 1 and p2.calls == 1
    assert state["ai_cooldown"]["gemini"] > NOW
    r2 = A.run_ai(inp, [], [p1, p2], state, NOW + 60)                 # gemini in cooldown: non viene richiamato
    assert p1.calls == 1 and r2["provider"] == "groq"


def test_all_providers_down_returns_non_disponibile():
    inp, _ = make_input()
    ps = [Fake("gemini", AIError("x", "network")), Fake("groq", AIError("x", "server")), Fake("openrouter", None, key=None)]
    r = A.run_ai(inp, [], ps, {}, NOW)
    assert r["status"] == "non_disponibile" and r["result"] is None
    assert [a["provider"] for a in r["attempts"]] == ["gemini", "groq", "openrouter"]
    assert r["attempts"][2]["esito"] == "chiave assente"


def test_invalid_output_is_discarded_without_second_generation():
    inp, _ = make_input()
    p1 = Fake("gemini", lambda u: json.dumps(good_answer(inp, avvisi=["Cadranno 99 mm."])))
    p2 = Fake("groq", lambda u: json.dumps(good_answer(inp)))
    r = A.run_ai(inp, [], [p1, p2], {}, NOW)
    assert r["status"] == "output_non_valido" and r["result"] is None and p2.calls == 0


def test_non_json_output_is_reported():
    inp, _ = make_input()
    r = A.run_ai(inp, [], [Fake("gemini", "Certo! Ecco il meteo")], {}, NOW)
    assert r["status"] == "output_non_valido"


def test_crosscheck_flags_ai_contradicting_consensus():
    inp, cons = make_input()
    ai = good_answer(inp)
    ai["probabilita"]["pioggia"]["24h"] = 5   # quasi tutte le fonti prevedono pioggia nelle 24h
    notes = A.crosscheck(ai, cons)
    assert any("24h" in n and "bassa" in n for n in notes)


# ------------------------------------------------------------------ ciclo completo
CFG = {"openmeteo_models": [{"id": "icon_d2", "label": "ICON-D2", "minutely": True},
                            {"id": "ecmwf_ifs025", "label": "ECMWF"}, {"id": "gfs_global", "label": "GFS"},
                            {"id": "modello_inesistente", "label": "Rotto"}],
       "metno": True, "metar": {"hours": 6, "max_age_min": 120}, "rainviewer": True,
       "eumetsat": {"layers": [{"name": "mtg_fd:rgb_geocolour", "label": "G"}], "frames": 3},
       "dpc": {"layers": [{"name": "radar:vmi", "label": "VMI"}], "frames": 12},
       "ai": {"enabled": True, "min_interval_min": 60}, "stale_after_min": 90}
PLACES = {"ai_place": "desio", "places": [PLACE]}
ENV = {"METNO_CONTACT": "me@example.org"}


def cycle(api, tmp_path, providers=None, cfg=CFG, now=NOW, env=ENV):
    return R.run_cycle(copy.deepcopy(cfg), PLACES, env, tmp_path, now=now, endpoints=api.endpoints(),
                       providers=providers, synthetic=True, log=lambda *_: None)


def test_full_cycle_with_one_broken_model_and_ai_ok(api, tmp_path):
    inp, _ = make_input()
    prov = [Fake("gemini", lambda u: json.dumps(good_answer({"fonti_ok": ["icon_d2"]})))]
    doc = cycle(api, tmp_path, prov)
    st = {s["id"]: s for s in doc["status"]}
    assert st["modello_inesistente"]["ok"] is False and st["icon_d2"]["ok"] and st["metno"]["ok"]
    assert doc["meta"]["synthetic"] is True                    # l'app deve mostrarlo, mai spacciarlo per vero
    pl = doc["places"][0]
    assert pl["consensus"]["windows"]["24h"]["n_sources"] == 4
    assert "modello_inesistente" not in pl["forecast_sources"]
    assert pl["observed"]["kind"] == "observed_metar" and pl["obs_sources"]["model_current"]["kind"] == "model_analysis"
    assert doc["ai"]["status"] == "ok" and doc["ai"]["place"] == "desio"
    saved = json.loads((tmp_path / "latest.json").read_text())
    assert saved["maps"]["dpc_radar"]["layers"][0]["period_s"] == 300
    assert saved["maps"]["rainviewer"]["past"] and saved["maps"]["eumetsat"]["layers"][0]["name"] == "mtg_fd:rgb_geocolour"
    assert (tmp_path / "status.json").exists() and (tmp_path / "history" / "forecast_log.jsonl").exists()


def test_ai_failure_after_success_keeps_last_good_time_but_no_stale_verdict(api, tmp_path):
    inp, _ = make_input()
    ok = [Fake("gemini", lambda u: json.dumps(good_answer(inp)))]
    d1 = cycle(api, tmp_path, ok)
    assert d1["ai"]["status"] == "ok"
    down = [Fake("gemini", AIError("x", "server"))]
    d2 = cycle(api, tmp_path, down, now=NOW + 2 * 3600)          # oltre l'intervallo minimo: nessun riuso
    assert d2["ai"]["status"] == "non_disponibile" and d2["ai"]["result"] is None
    assert d2["ai"]["last_ok"] == d1["ai"]["generated"] and d2["ai"]["place"] == "desio"


def test_cycle_survives_everything_but_forecast_down_is_not_overwritten(api, tmp_path):
    cycle(api, tmp_path, [])                                    # ciclo buono: scrive latest.json
    before = (tmp_path / "latest.json").read_text()
    for p in ("/om", "/metno", "/metar", "/rv", "/wms", "/dpc"):
        api.fail[p] = "500"
    doc = cycle(api, tmp_path, [], now=NOW + 1800)
    assert doc["_any_forecast"] is False
    assert (tmp_path / "latest.json").read_text() == before     # ultimo dato buono preservato, con la sua età reale
    s = json.loads((tmp_path / "status.json").read_text())
    assert s["any_forecast"] is False and all(not x["ok"] for x in s["status"])
    st = {x["id"]: x for x in s["status"]}
    assert st["icon_d2"]["last_ok"] is not None and st["icon_d2"]["fail_streak"] == 1   # "ultimo dato buono"


def test_ai_down_still_publishes_statistical_consensus(api, tmp_path):
    doc = cycle(api, tmp_path, [Fake("gemini", AIError("quota", "rate_limit")), Fake("groq", AIError("x", "timeout"))])
    assert doc["ai"]["status"] == "non_disponibile" and doc["ai"]["result"] is None
    assert doc["places"][0]["consensus"]["windows"]["3h"]["vars"]["temp_mean"]["c"] is not None
    assert (tmp_path / "latest.json").exists()


def test_radar_failure_does_not_stop_forecasts(api, tmp_path):
    api.fail["/rv"] = "500"
    api.fail["/wms"] = "json"
    doc = cycle(api, tmp_path, [])
    assert doc["maps"]["rainviewer"] is None and doc["maps"]["eumetsat"] is None
    assert doc["places"][0]["consensus"] is not None


def test_ai_reuses_recent_verdict_to_save_quota(api, tmp_path):
    inp, _ = make_input()
    p = Fake("gemini", lambda u: json.dumps(good_answer({"fonti_ok": ["icon_d2"]})))
    cycle(api, tmp_path, [p])
    doc2 = cycle(api, tmp_path, [p], now=NOW + 1800)
    assert p.calls == 1 and doc2["ai"].get("reused") is True
    doc3 = cycle(api, tmp_path, [p], now=NOW + 3700)
    assert p.calls == 2 and not doc3["ai"].get("reused")


def test_missing_metno_contact_fails_only_that_source(api, tmp_path):
    doc = cycle(api, tmp_path, [], env={})
    st = {s["id"]: s for s in doc["status"]}
    assert st["metno"]["ok"] is False and st["metno"]["error_kind"] == "config" and st["icon_d2"]["ok"]
