"""Modello dati comune e isolamento delle fonti."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from ..http import SourceError
from ..util import iso_utc, now_ts

# Variabili interne normalizzate (unità: °C, mm, km/h, %, hPa, m, J/kg, cm).
VARS = ("temp", "precip", "pop", "snow", "snow_depth", "wind", "gust",
        "cloud", "fzl", "uv", "pres", "cape", "wcode")


@dataclass
class Forecast:
    """Previsione normalizzata di una fonte per un luogo.

    time[i] = inizio dello step (unix UTC); step_s[i] = durata dello step in secondi.
    vars[nome][i] = valore (None se mancante). Precipitazione/neve = totale dello step;
    le altre variabili sono istantanee (o media/max dello step, vedi doc fonte).
    """
    source_id: str
    label: str
    time: list[int]
    step_s: list[int]
    vars: dict[str, list]
    meta: dict = field(default_factory=dict)

    def has(self, name: str) -> bool:
        return any(v is not None for v in self.vars.get(name, []))


@dataclass
class SourceResult:
    id: str
    label: str
    ok: bool
    took_ms: int
    error: str | None = None
    error_kind: str | None = None
    forecast: Forecast | None = None
    payload: dict | None = None  # per fonti non-previsione (osservazioni, radar...)
    fetched_at: int = field(default_factory=now_ts)

    def status(self) -> dict:
        return {"id": self.id, "label": self.label, "ok": self.ok,
                "took_ms": self.took_ms, "error": self.error,
                "error_kind": self.error_kind, "fetched_at": iso_utc(self.fetched_at)}


def safe_call(source_id: str, label: str, fn, *args, **kwargs) -> SourceResult:
    """Esegue fn isolando qualsiasi errore: una fonte che cade non ferma le altre.

    fn deve ritornare un Forecast oppure un dict (payload).
    """
    t0 = time.monotonic()
    try:
        out = fn(*args, **kwargs)
    except SourceError as e:
        return SourceResult(source_id, label, False, int((time.monotonic() - t0) * 1000),
                            error=str(e)[:300], error_kind=e.kind)
    except Exception as e:  # noqa: BLE001 - l'isolamento è lo scopo
        return SourceResult(source_id, label, False, int((time.monotonic() - t0) * 1000),
                            error=f"{type(e).__name__}: {e}"[:300], error_kind="exception")
    took = int((time.monotonic() - t0) * 1000)
    if isinstance(out, Forecast):
        return SourceResult(source_id, label, True, took, forecast=out)
    return SourceResult(source_id, label, True, took, payload=out)
