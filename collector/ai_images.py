"""Immagini leggere per l'AI con visione (solo Gemini): radar RainViewer e, se possibile,
satellite EUMETSAT. Best effort: qualsiasi errore => nessuna immagine, l'AI lavora sul solo JSON."""
from __future__ import annotations

import io
import math

from . import http
from .http import SourceError


def _tile_xy(lat: float, lon: float, z: int):
    n = 2 ** z
    x = (lon + 180.0) / 360.0 * n
    lat_r = math.radians(lat)
    y = (1.0 - math.asinh(math.tan(lat_r)) / math.pi) / 2.0 * n
    return int(x), int(y), x - int(x), y - int(y)


def radar_image(place: dict, rv: dict, z: int = 6, size: int = 512, back_min: int = 60, session=None):
    """Un tile radar (ultimo frame) su sfondo scuro con mirino sul luogo. Ritorna PNG bytes o None."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    frames = rv.get("past") or []
    if not frames:
        return None
    last = frames[-1]
    x, y, fx, fy = _tile_xy(place["lat"], place["lon"], z)
    url = f"{rv['host']}{last['path']}/{size}/{z}/{x}/{y}/2/1_1.png"
    try:
        data, ctype = http.get_bytes(url, session=session, timeout=20, retries=1)
        tile = Image.open(io.BytesIO(data)).convert("RGBA")
    except (SourceError, OSError):
        return None
    bg = Image.new("RGBA", tile.size, (28, 32, 42, 255))
    bg.alpha_composite(tile)
    d = ImageDraw.Draw(bg)
    cx, cy = fx * tile.size[0], fy * tile.size[1]
    d.line([(cx - 14, cy), (cx + 14, cy)], fill=(255, 255, 255, 255), width=2)
    d.line([(cx, cy - 14), (cx, cy + 14)], fill=(255, 255, 255, 255), width=2)
    out = io.BytesIO()
    bg.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()


def satellite_image(place: dict, sat: dict, layer_idx: int = 0, session=None):
    """GetMap EPSG:4326 (confermato dal catalogo) di ~4x6 gradi attorno al luogo."""
    if not sat or not sat.get("layers"):
        return None
    lyr = sat["layers"][layer_idx]
    lat, lon = place["lat"], place["lon"]
    # WMS 1.3.0 con EPSG:4326: ordine assi lat,lon
    bbox = f"{lat - 2.0:.3f},{lon - 3.0:.3f},{lat + 2.0:.3f},{lon + 3.0:.3f}"
    try:
        data, ctype = http.get_bytes(sat["wms"], params={
            "service": "WMS", "version": "1.3.0", "request": "GetMap", "layers": lyr["name"],
            "styles": "", "crs": "EPSG:4326", "bbox": bbox, "width": 480, "height": 320,
            "format": "image/png", "time": lyr["frames"][-1]}, session=session, timeout=40, retries=1)
    except SourceError:
        return None
    return data if ctype.startswith("image/") and len(data) > 500 else None
