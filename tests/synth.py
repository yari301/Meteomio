"""SOLO TEST. Risposte SINTETICHE costruite dalla struttura documentata delle API.

Non sono catture reali (il workspace non ha rete verso le fonti): servono a provare parsing,
isolamento dei guasti e logica. Non vanno mai usate come dati dell'app. Il workflow
"Verifica fonti" salva campioni reali in data/probe/ con cui sostituirle.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from collector.util import TZ, iso_utc

# 27/11/2026 12:00 locale
NOW = int(datetime(2026, 11, 27, 12, 0, tzinfo=TZ).timestamp())
MIDNIGHT = int(datetime(2026, 11, 27, 0, 0, tzinfo=TZ).timestamp())

# offset di temperatura e pioggia per modello (gfs "diverge" apposta)
MODEL_PROFILE = {
    "icon_d2": {"dt": 0.0, "rain_hours": range(14, 18), "horizon_h": 48},
    "icon_eu": {"dt": 0.3, "rain_hours": range(14, 18), "horizon_h": 120},
    "ecmwf_ifs025": {"dt": 0.5, "rain_hours": range(15, 18), "horizon_h": 168},
    "gfs_global": {"dt": 5.0, "rain_hours": range(0), "horizon_h": 168},
}


def openmeteo_forecast(model: str, minutely: bool = False, drop: tuple[str, ...] = ()) -> dict:
    prof = MODEL_PROFILE.get(model, {"dt": 0.0, "rain_hours": range(0), "horizon_h": 168})
    n = 168
    times = [MIDNIGHT + 3600 * i for i in range(n)]

    def col(fn):
        return [fn(i) if i < prof["horizon_h"] else None for i in range(n)]

    hourly = {
        "time": times,
        "temperature_2m": col(lambda i: 8 + prof["dt"] + (i % 24) / 6),
        "precipitation": col(lambda i: 1.2 if i in prof["rain_hours"] else 0.0),
        "precipitation_probability": [None] * n,
        "snowfall": col(lambda i: 0.0),
        "snow_depth": col(lambda i: 0.0),
        "wind_speed_10m": col(lambda i: 6.0 + (i % 5)),
        "wind_gusts_10m": col(lambda i: 14.0 + (i % 7)),
        "cloud_cover": col(lambda i: 60),
        "freezing_level_height": col(lambda i: 2400),
        "uv_index": col(lambda i: 1.0),
        "pressure_msl": col(lambda i: 1015.0),
        "cape": col(lambda i: 10),
        "weather_code": col(lambda i: 3),
    }
    for k in drop:
        hourly.pop(k, None)
    out = {"latitude": 45.62, "longitude": 9.21, "elevation": 200.0, "utc_offset_seconds": 3600,
           "hourly": hourly}
    if minutely:
        start = NOW - NOW % 900
        out["minutely_15"] = {"time": [start + 900 * k for k in range(48)],
                              "precipitation": [0.3 if 8 <= k <= 12 else 0.0 for k in range(48)]}
    return out


def openmeteo_current() -> dict:
    return {"latitude": 45.62, "longitude": 9.21, "current": {
        "time": NOW, "temperature_2m": 9.4, "relative_humidity_2m": 80, "precipitation": 0.0,
        "weather_code": 3, "cloud_cover": 90, "pressure_msl": 1014.8, "wind_speed_10m": 5.0,
        "wind_gusts_10m": 12.0, "wind_direction_10m": 200}}


def metno_compact() -> dict:
    ts = []
    for i in range(0, 60):
        t = NOW - NOW % 3600 + 3600 * i
        entry = {"time": iso_utc(t), "data": {"instant": {"details": {
            "air_temperature": 8.5 + (i % 24) / 6, "wind_speed": 2.0, "wind_speed_of_gust": 4.5,
            "cloud_area_fraction": 70.0, "air_pressure_at_sea_level": 1014.0,
            "ultraviolet_index_clear_sky": 0.8}}}}
        if i < 48:
            entry["data"]["next_1_hours"] = {"details": {"precipitation_amount": 0.4 if 15 <= i <= 17 else 0.0}}
        elif i < 59:
            entry["data"]["next_6_hours"] = {"details": {"precipitation_amount": 0.0}}
        ts.append(entry)
    return {"properties": {"meta": {"updated_at": iso_utc(NOW - 600)}, "timeseries": ts}}


def metar_list() -> list[dict]:
    base = NOW - 600
    return [
        {"icaoId": "LIML", "obsTime": base, "temp": 9, "dewp": 7, "wdir": 190, "wspd": 6, "wgst": None,
         "altim": 1015, "visib": "6+", "wxString": "", "rawOb": "LIML ...", "lat": 45.45, "lon": 9.28},
        {"icaoId": "LIMC", "obsTime": base, "temp": 8, "dewp": 7, "wdir": 200, "wspd": 5, "wgst": 12,
         "altim": 1014, "visib": 10, "wxString": "-RA", "rawOb": "LIMC ...", "lat": 45.63, "lon": 8.72},
        {"icaoId": "LIME", "obsTime": base - 1800, "temp": 9, "wspd": 4, "altim": 1015,
         "wxString": "", "rawOb": "LIME ...", "lat": 45.67, "lon": 9.70},
    ]


def rainviewer_json() -> dict:
    t0 = NOW - NOW % 600
    return {"version": "2.0", "generated": NOW, "host": "http://127.0.0.1:0",
            "radar": {"past": [{"time": t0 - 600 * k, "path": f"/v2/radar/{t0 - 600 * k}"} for k in range(5, -1, -1)],
                      "nowcast": []}}


def eumetsat_caps(layers=("mtg_fd:rgb_geocolour", "msg_fes:ir108")) -> str:
    end = iso_utc(NOW - 900)
    ls = "".join(f"<Layer><Name>{n}</Name><Title>{n}</Title>"
                 f'<Dimension name="time" units="ISO8601" default="{end}">2026-11-20T00:00:00.000Z/{end}/PT15M</Dimension></Layer>'
                 for n in layers)
    return ('<?xml version="1.0"?><WMS_Capabilities version="1.3.0" xmlns="http://www.opengis.net/wms">'
            f"<Capability><Layer><Title>root</Title>{ls}</Layer></Capability></WMS_Capabilities>")


def dpc_caps_111(layers=("radar:vmi",)) -> str:
    end = iso_utc(NOW - 300)
    ls = "".join(f"<Layer><Name>{n}</Name><Title>{n}</Title><Dimension name=\"time\" units=\"ISO8601\"/>"
                 f"<Extent name=\"time\" default=\"{end}\">2026-11-26T00:00:00.000Z/{end}/PT5M</Extent></Layer>"
                 for n in layers)
    return f'<?xml version="1.0"?><WMT_MS_Capabilities version="1.1.1"><Capability><Layer><Title>r</Title>{ls}</Layer></Capability></WMT_MS_Capabilities>'


class FakeAPI:
    """Server locale. `fail[path_prefix]` = ('500'|'429'|'json'|'slow'|'404', ...) per simulare guasti."""

    def __init__(self):
        self.fail: dict[str, str] = {}
        self.hits: dict[str, int] = {}
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                u = urlparse(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                outer.hits[u.path] = outer.hits.get(u.path, 0) + 1
                mode = outer.fail.get(u.path) or outer.fail.get(u.path + "?" + q.get("models", ""))
                if mode == "500":
                    return self._send(500, b"boom", "text/plain")
                if mode == "429":
                    return self._send(429, b"slow down", "text/plain", {"Retry-After": "120"})
                if mode == "404":
                    return self._send(404, b"nope", "text/plain")
                if mode == "json":
                    return self._send(200, b"<html>not json</html>", "application/json")
                if u.path == "/om":
                    if "current" in q:
                        return self._json(openmeteo_current())
                    m = q.get("models", "icon_d2")
                    if m == "modello_inesistente":
                        return self._send(400, b'{"error":true,"reason":"Cannot initialize model"}', "application/json")
                    return self._json(openmeteo_forecast(m, minutely="minutely_15" in q))
                if u.path == "/metno":
                    # Expires volutamente nel passato rispetto all'orologio reale
                    return self._json(metno_compact(), {"Expires": "Thu, 01 Jan 2026 00:00:00 GMT"})
                if u.path == "/metar":
                    return self._json(metar_list())
                if u.path == "/rv":
                    return self._json(rainviewer_json())
                if u.path == "/dpc":
                    return self._send(200, dpc_caps_111().encode(), "text/xml")
                if u.path == "/wms":
                    return self._send(200, eumetsat_caps().encode(), "text/xml")
                self._send(404, b"?", "text/plain")

            def _json(self, obj, headers=None):
                self._send(200, json.dumps(obj).encode(), "application/json", headers)

            def _send(self, code, body, ctype, headers=None):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.server.shutdown()

    def endpoints(self) -> dict:
        return {"openmeteo": self.url + "/om", "metno": self.url + "/metno", "metar": self.url + "/metar",
                "rainviewer": self.url + "/rv", "eumetsat": self.url + "/wms", "dpc": self.url + "/dpc"}
