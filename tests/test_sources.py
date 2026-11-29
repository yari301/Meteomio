"""Parsing delle fonti e comportamento HTTP. Input SINTETICI (vedi synth.py)."""
import pytest

from collector import http
from collector.http import SourceError
from collector.sources import arpa, maps, metar, metno, openmeteo
from collector.sources.base import safe_call
from tests import synth
from tests.synth import NOW

PLACE = {"id": "desio", "lat": 45.62, "lon": 9.21, "elevation_m": 200, "metar": ["LIML", "LIMC", "LIME"]}


# ------------------------------------------------------------------ Open-Meteo
def test_openmeteo_parse_ok_and_missing_vars_become_none():
    fc = openmeteo.parse_hourly(synth.openmeteo_forecast("icon_d2"), "icon_d2", "ICON-D2")
    assert len(fc.time) == 168 and fc.step_s[0] == 3600
    assert fc.vars["temp"][0] is not None and fc.vars["temp"][100] is None  # oltre l'orizzonte 48h
    assert fc.vars["pop"][0] is None  # non-ensemble: probabilità assente = None, non 0


def test_openmeteo_accepts_suffixed_keys():
    j = synth.openmeteo_forecast("icon_d2")
    h = j["hourly"]
    j["hourly"] = {("time" if k == "time" else f"{k}_icon_d2"): v for k, v in h.items()}
    fc = openmeteo.parse_hourly(j, "icon_d2", "x")
    assert fc.vars["temp"][0] is not None


def test_openmeteo_rejects_empty_and_inconsistent():
    with pytest.raises(SourceError) as e:
        openmeteo.parse_hourly({"hourly": {}}, "m", "m")
    assert e.value.kind == "parse"
    j = synth.openmeteo_forecast("icon_d2")
    j["hourly"]["temperature_2m"] = j["hourly"]["temperature_2m"][:10]
    with pytest.raises(SourceError):
        openmeteo.parse_hourly(j, "icon_d2", "x")
    j = synth.openmeteo_forecast("icon_d2")
    j["hourly"]["temperature_2m"] = [None] * 168
    with pytest.raises(SourceError) as e:
        openmeteo.parse_hourly(j, "icon_d2", "x")
    assert e.value.kind == "no_data"


def test_openmeteo_minutely_and_elevation_param(api):
    fc = openmeteo.fetch_model(PLACE, {"id": "icon_d2", "label": "I", "minutely": True}, base=api.url + "/om")
    assert fc.meta["minutely_15"]["precip"][8] == 0.3
    # la quota reale viene davvero passata (non il DEM)
    seen = {}
    orig = http.get_json

    def spy(url, **kw):
        seen.update(kw["params"])
        return orig(url, **kw)

    http.get_json = spy
    try:
        openmeteo.fetch_model({**PLACE, "elevation_m": 2912}, {"id": "icon_d2"}, base=api.url + "/om")
    finally:
        http.get_json = orig
    assert seen["elevation"] == 2912 and seen["timeformat"] == "unixtime" and seen["wind_speed_unit"] == "kmh"


def test_openmeteo_invalid_model_is_isolated_error(api):
    r = safe_call("x", "X", openmeteo.fetch_model, PLACE, {"id": "modello_inesistente"}, api.url + "/om")
    assert not r.ok and r.error_kind == "http" and "Cannot initialize" in r.error


# ------------------------------------------------------------------ MET Norway
def test_metno_parse_units_and_steps():
    fc = metno.parse(synth.metno_compact())
    assert fc.step_s[0] == 3600 and fc.step_s[-1] == 21600
    assert fc.vars["wind"][0] == pytest.approx(2.0 * 3.6)  # m/s -> km/h
    assert fc.vars["precip"][17] == 0.4


def test_metno_requires_contact():
    with pytest.raises(SourceError) as e:
        metno.user_agent(None)
    assert e.value.kind == "config"
    assert "contatto" in metno.user_agent("me@example.org")


def test_metno_truncates_coordinates_and_caches(api, tmp_path):
    f1 = metno.fetch({**PLACE, "lat": 45.62345678, "lon": 9.2111119}, "me@example.org", tmp_path, base=api.url + "/metno")
    assert f1.vars["temp"][0] is not None
    assert api.hits["/metno"] == 1
    # Expires nel passato (come manda il server finto): una nuova richiesta è lecita
    metno.fetch(PLACE, "me@example.org", tmp_path, base=api.url + "/metno")
    assert api.hits["/metno"] == 2
    # Expires nel futuro: MET Norway vieta di ripetere la richiesta => nessuna chiamata
    import json
    import time
    cp = tmp_path / "metno_desio.json"
    c = json.loads(cp.read_text())
    c["expires_ts"] = int(time.time()) + 600
    cp.write_text(json.dumps(c))
    f3 = metno.fetch(PLACE, "me@example.org", tmp_path, base=api.url + "/metno")
    assert api.hits["/metno"] == 2 and f3.vars["temp"][0] is not None


def test_metno_bad_structure():
    with pytest.raises(SourceError):
        metno.parse({"properties": {}})


# ------------------------------------------------------------------ METAR
def test_metar_parse_conversions():
    recs = metar.parse(synth.metar_list())
    limc = next(r for r in recs if r["icao"] == "LIMC")
    assert limc["wind"] == pytest.approx(5 * 1.852, abs=0.1)
    assert limc["gust"] == pytest.approx(12 * 1.852, abs=0.1)
    assert limc["raining"] is True and next(r for r in recs if r["icao"] == "LIML")["raining"] is False


def test_metar_combine_ignores_old_and_weights_by_distance():
    recs = metar.parse(synth.metar_list())
    latest = {r["icao"]: r for r in recs}
    obs = metar.combine_latest(latest, PLACE, max_age_s=1200, now=NOW)  # LIME (30 min) escluso
    assert obs["stations"] == ["LIMC", "LIML"]
    assert 8 < obs["temp"] < 9.2 and obs["temp"] > 8.5  # LIML è molto più vicino: pesa di più
    assert obs["raining"] is True and obs["kind"] == "observed_metar"
    assert metar.combine_latest(latest, PLACE, max_age_s=10, now=NOW) is None


def test_metar_empty_or_wrong_shape_errors():
    with pytest.raises(SourceError):
        metar.parse({"error": "x"})
    with pytest.raises(SourceError) as e:
        metar.parse([])
    assert e.value.kind == "no_data"


# ------------------------------------------------------------------ mappe
def test_rainviewer_parse_and_errors():
    d = maps.parse_rainviewer(synth.rainviewer_json())
    assert len(d["past"]) == 6 and d["max_zoom"] == 7 and "RainViewer" in d["attribution"]
    with pytest.raises(SourceError):
        maps.parse_rainviewer({"radar": {"past": []}, "host": "h"})
    with pytest.raises(SourceError):
        maps.parse_rainviewer({"nope": 1})


def test_eumetsat_time_dimension_and_missing_layer():
    xml = synth.eumetsat_caps()
    dim = maps.parse_time_dimension(xml, "mtg_fd:rgb_geocolour")
    assert dim["period_s"] == 900
    frames = maps.build_frames(dim["end"], dim["period_s"], 4)
    assert len(frames) == 4 and frames[-1].endswith(".000Z")
    with pytest.raises(SourceError) as e:
        maps.parse_time_dimension(xml, "layer:inesistente")
    assert e.value.kind == "not_found"
    with pytest.raises(SourceError):
        maps.parse_time_dimension("<<non xml", "x")


def test_dpc_wms_111_extent_time_dimension(api):
    d = maps.fetch_dpc([{"name": "radar:vmi", "label": "VMI"}, {"name": "radar:sri", "label": "SRI"}],
                       wms=api.url + "/dpc", n_frames=12)
    assert d["layers"][0]["period_s"] == 300 and len(d["layers"][0]["frames"]) == 12
    assert d["layer_errors"] and "radar:sri" in d["layer_errors"][0]       # layer non presente: isolato
    assert "CC BY-SA" in d["attribution"] and d["version"] == "1.1.1"


def test_eumetsat_partial_layers(api):
    d = maps.fetch_eumetsat([{"name": "mtg_fd:rgb_geocolour", "label": "G"},
                             {"name": "msg_fes:inesistente", "label": "X"}], wms=api.url + "/wms")
    assert [l["name"] for l in d["layers"]] == ["mtg_fd:rgb_geocolour"] and d["layer_errors"]
    with pytest.raises(SourceError):
        maps.fetch_eumetsat([{"name": "zzz", "label": "Z"}], wms=api.url + "/wms")


# ------------------------------------------------------------------ ARPA
def test_arpa_sensor_selection_prefers_close_and_active():
    rows = [
        {"idsensore": "1", "tipologia": "Temperatura", "lat": "46.5", "lng": "9.2"},          # lontano
        {"idsensore": "2", "tipologia": "Temperatura", "lat": "45.60", "lng": "9.20"},        # vicino
        {"idsensore": "3", "tipologia": "Temperatura", "lat": "45.61", "lng": "9.21", "datastop": "2020-01-01"},
        {"idsensore": "4", "tipologia": "Precipitazione", "lat": "45.62", "lng": "9.22"},
        {"idsensore": "5", "tipologia": "Radiazione Globale", "lat": "45.62", "lng": "9.22"},
    ]
    ch = arpa.find_sensors(rows, place=PLACE)
    assert [r["idsensore"] for r in ch["temp"]] == ["2"]
    assert [r["idsensore"] for r in ch["precip"]] == ["4"]


def test_arpa_not_configured_is_config_error():
    with pytest.raises(SourceError) as e:
        arpa.fetch({"id": "x", "lat": 1, "lon": 1}, NOW)
    assert e.value.kind == "config"


# ------------------------------------------------------------------ HTTP
def test_http_retry_then_success(api):
    api.fail["/om"] = "500"
    with pytest.raises(SourceError) as e:
        http.get_json(api.url + "/om", params={"models": "icon_d2"}, retries=2)
    assert e.value.kind == "server" and api.hits["/om"] == 3


def test_http_429_with_long_retry_after_gives_up_fast(api):
    api.fail["/om"] = "429"
    with pytest.raises(SourceError) as e:
        http.get_json(api.url + "/om", retries=3)
    assert e.value.kind == "rate_limit" and api.hits["/om"] == 1


def test_http_404_not_retried_and_bad_json_classified(api):
    api.fail["/om"] = "404"
    with pytest.raises(SourceError) as e:
        http.get_json(api.url + "/om", retries=3)
    assert e.value.kind == "not_found" and api.hits["/om"] == 1
    api.fail["/om"] = "json"
    with pytest.raises(SourceError) as e:
        http.get_json(api.url + "/om", retries=0)
    assert e.value.kind == "parse"


def test_http_network_error_classified():
    with pytest.raises(SourceError) as e:
        http.get_json("http://127.0.0.1:9/x", retries=0, timeout=2)
    assert e.value.kind == "network"


def test_safe_call_isolates_unexpected_exceptions():
    def boom():
        raise ZeroDivisionError("x")

    r = safe_call("s", "S", boom)
    assert not r.ok and r.error_kind == "exception" and "ZeroDivisionError" in r.error
