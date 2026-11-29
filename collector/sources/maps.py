"""Radar (RainViewer) e satellite (EUMETSAT View, WMS 1.3.0): solo metadati leggeri.

Il job non scarica animazioni: salva l'elenco dei frame validi, il browser scarica i
tile direttamente. Così nel JSON non ci sono immagini e i frame restano leggeri.

Verificato sulla documentazione:
- RainViewer: nessuna chiave, uso personale ok, zoom max 7, past = ultime 2 h a passi di
  10 min, attribuzione obbligatoria ("Weather data by RainViewer"). Se nowcast/satellite
  siano ancora serviti NON è chiaro dalle pagine lette: si legge solo ciò che c'è.
- Radar DPC: WMS pubblico senza chiave (radar-geowebcache.protezionecivile.it/service/wms), layer
  `radar:vmi` confermato dagli esempi della documentazione; altri layer (es. SRI) NON confermati.
  Il tempo è in <Extent name="time"> (WMS 1.1.1), passo PT5M. La documentazione avverte che le
  API sono cambiate il 12/01/2026: il workflow "Verifica fonti" ricontrolla tutto.
- EUMETSAT View: GetCapabilities risponde (WMS 1.3.0), layer msg_fes:*, mtg_fd:*, tempo
  con periodo PT15M/PT10M. Il supporto di EPSG:3857 NON è confermato (nel catalogo letto
  compaiono solo EPSG:4326 e CRS:84): lo verifichiamo con un GetMap reale.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from .. import http
from ..http import SourceError
from ..util import iso_utc, now_ts, parse_iso

RAINVIEWER = "https://api.rainviewer.com/public/weather-maps.json"
EUMETSAT_WMS = "https://view.eumetsat.int/geoserver/wms"
DPC_WMS = "https://radar-geowebcache.protezionecivile.it/service/wms"

_DUR = re.compile(r"^P(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)$")


def parse_duration_s(s: str) -> int:
    m = _DUR.match(s.strip())
    if not m:
        raise SourceError(f"durata ISO non riconosciuta: {s}", kind="parse")
    h, mi, se = (int(x) if x else 0 for x in m.groups())
    return h * 3600 + mi * 60 + se


# ---------------- RainViewer ----------------

def parse_rainviewer(j: dict) -> dict:
    if not isinstance(j, dict) or "radar" not in j or "host" not in j:
        raise SourceError("RainViewer: struttura inattesa (mancano 'radar' o 'host')", kind="parse")
    past = [{"t": int(f["time"]), "path": f["path"]} for f in (j["radar"].get("past") or [])
            if "time" in f and "path" in f]
    nowcast = [{"t": int(f["time"]), "path": f["path"]} for f in (j["radar"].get("nowcast") or [])
               if "time" in f and "path" in f]
    if not past:
        raise SourceError("RainViewer: nessun frame radar passato", kind="no_data")
    return {"host": j["host"], "generated": j.get("generated"), "past": past,
            "nowcast": nowcast, "max_zoom": 7,
            "attribution": "Weather data by RainViewer (rainviewer.com)"}


def fetch_rainviewer(url: str = RAINVIEWER, session=None) -> dict:
    j, _ = http.get_json(url, session=session)
    return parse_rainviewer(j)


# ---------------- EUMETSAT ----------------

def _find_layer(root: ET.Element, name: str):
    for el in root.iter():
        if el.tag.endswith("}Layer") or el.tag == "Layer":
            n = None
            for ch in el:
                if ch.tag.endswith("}Name") or ch.tag == "Name":
                    n = (ch.text or "").strip()
                    break
            if n == name:
                return el
    return None


def parse_time_dimension(capabilities_xml: str, layer: str) -> dict:
    """Ritorna {end, period_s, start} dal <Dimension name="time"> del layer."""
    try:
        root = ET.fromstring(capabilities_xml)
    except ET.ParseError as e:
        raise SourceError(f"GetCapabilities non è XML valido: {e}", kind="parse")
    el = _find_layer(root, layer)
    if el is None:
        raise SourceError(f"layer {layer} assente nel catalogo", kind="not_found")
    default = None
    txt = ""
    for ch in el:
        is_dim = ch.tag.endswith("}Dimension") or ch.tag == "Dimension"
        is_ext = ch.tag.endswith("}Extent") or ch.tag == "Extent"
        if (is_dim or is_ext) and ch.get("name") == "time" and (ch.text or "").strip():
            txt = (ch.text or "").strip()   # 1.3.0: <Dimension>; 1.1.1: <Extent name="time">
            default = ch.get("default")
    if not txt:
        raise SourceError(f"layer {layer} senza dimensione tempo", kind="parse")
    last = txt.split(",")[-1].strip()      # più intervalli: prendo l'ultimo
    parts = last.split("/")
    if len(parts) == 3:
        return {"start": parse_iso(parts[0]), "end": parse_iso(parts[1]),
                "period_s": parse_duration_s(parts[2])}
    raise SourceError(f"dimensione tempo non riconosciuta (elenco di istanti?): {txt[:80]}", kind="parse")


def build_frames(end: int, period_s: int, n: int) -> list[str]:
    return [iso_utc(end - k * period_s).replace("Z", ".000Z") for k in range(n - 1, -1, -1)]


def fetch_wms_time_layers(wms: str, layers: list[dict], n_frames: int = 6, version: str = "1.3.0",
                          extra: dict | None = None, attribution: str = "", session=None) -> dict:
    """GetCapabilities + dimensione tempo di ciascun layer richiesto. Layer assenti => layer_errors."""
    params = {"service": "WMS", "request": "GetCapabilities", "version": version, **(extra or {})}
    resp = http.request(wms, params=params, session=session, timeout=45)
    xml = resp.text
    out_layers, errors = [], []
    for lyr in layers:
        try:
            dim = parse_time_dimension(xml, lyr["name"])
            out_layers.append({"name": lyr["name"], "label": lyr["label"],
                               "period_s": dim["period_s"], "end": iso_utc(dim["end"]),
                               "age_min": round((now_ts() - dim["end"]) / 60),
                               "frames": build_frames(dim["end"], dim["period_s"], n_frames)})
        except SourceError as e:
            errors.append(f"{lyr['name']}: {e}")
    if not out_layers:
        raise SourceError("WMS: nessun layer utilizzabile (" + "; ".join(errors) + ")", kind="no_data")
    return {"wms": wms, "version": version, "layers": out_layers, "layer_errors": errors,
            "attribution": attribution}


def fetch_eumetsat(layers: list[dict], wms: str = EUMETSAT_WMS, n_frames: int = 6, session=None) -> dict:
    d = fetch_wms_time_layers(wms, layers, n_frames, "1.3.0", attribution="© EUMETSAT", session=session)
    d["crs3857_ok"] = None  # da verificare con test_getmap_3857 (workflow Verifica fonti)
    return d


def fetch_dpc(layers: list[dict], wms: str = DPC_WMS, n_frames: int = 24, session=None) -> dict:
    """Radar nazionale Protezione Civile (WMS 1.1.1, geowebcache, nessuna chiave, CC BY-SA 4.0)."""
    return fetch_wms_time_layers(wms, layers, n_frames, "1.1.1", extra={"TILED": "true"},
                                 attribution="Radar-DPC, Dipartimento della Protezione Civile (CC BY-SA 4.0)",
                                 session=session)


def test_getmap_3857(wms: str, layer: str, time_iso: str, session=None) -> bool:
    """GetMap reale 64x64 in EPSG:3857: ritorna True solo se arriva un'immagine."""
    try:
        data, ctype = http.get_bytes(wms, params={
            "service": "WMS", "version": "1.3.0", "request": "GetMap", "layers": layer,
            "styles": "", "crs": "EPSG:3857", "width": 64, "height": 64,
            "bbox": "700000,5600000,1500000,6000000", "format": "image/png",
            "time": time_iso}, session=session, timeout=30, retries=1)
    except SourceError:
        return False
    return ctype.startswith("image/") and len(data) > 100
