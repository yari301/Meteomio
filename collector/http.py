"""HTTP con timeout, retry/backoff, gestione 429 e cache condizionale.

Ogni errore diventa SourceError con un `kind` stabile, così il runner può
isolare le fonti e la UI può mostrare "non disponibile" con la causa.
"""
from __future__ import annotations

import json
import random
import time
from pathlib import Path

import requests

from .util import now_ts

# Sostituibile nei test per non aspettare davvero.
_sleep = time.sleep

DEFAULT_TIMEOUT = 20
MAX_RETRY_AFTER = 20  # oltre questo non aspettiamo: passiamo oltre


class SourceError(Exception):
    def __init__(self, message: str, kind: str = "error", status: int | None = None):
        super().__init__(message)
        self.kind = kind
        self.status = status


def _classify(status: int) -> str:
    if status == 429:
        return "rate_limit"
    if status in (401, 403):
        return "auth"
    if status == 404:
        return "not_found"
    if 500 <= status < 600:
        return "server"
    return "http"


def request(url: str, *, params=None, headers=None, timeout: float = DEFAULT_TIMEOUT,
            retries: int = 3, backoff: float = 1.5, method: str = "GET",
            json_body=None, session: requests.Session | None = None):
    """Esegue la richiesta con retry su rete/5xx/429(breve). Ritorna requests.Response."""
    s = session or requests
    last: SourceError | None = None
    for attempt in range(retries + 1):
        try:
            resp = s.request(method, url, params=params, headers=headers,
                             timeout=timeout, json=json_body)
        except requests.Timeout as e:
            last = SourceError(f"timeout: {e}", kind="timeout")
        except requests.RequestException as e:
            last = SourceError(f"rete: {e}", kind="network")
        else:
            if resp.status_code == 304 or resp.ok:
                return resp
            kind = _classify(resp.status_code)
            snippet = (resp.text or "")[:200].replace("\n", " ")
            last = SourceError(f"HTTP {resp.status_code}: {snippet}", kind=kind,
                               status=resp.status_code)
            if kind == "rate_limit":
                ra = resp.headers.get("Retry-After", "")
                wait = float(ra) if ra.replace(".", "", 1).isdigit() else None
                if wait is None or wait > MAX_RETRY_AFTER or attempt >= retries:
                    raise last
                _sleep(wait)
                continue
            if kind != "server":
                raise last  # 4xx: inutile riprovare
        if attempt < retries:
            _sleep(backoff * (2 ** attempt) + random.uniform(0, 0.5))
    assert last is not None
    raise last


def get_json(url: str, **kw):
    """GET -> (dati, meta). meta = {status, headers, from_cache}."""
    resp = request(url, **kw)
    try:
        data = resp.json()
    except ValueError as e:
        raise SourceError(f"risposta non JSON: {e}", kind="parse")
    return data, {"status": resp.status_code, "headers": dict(resp.headers), "from_cache": False}


def get_json_cached(url: str, cache_path: Path, **kw):
    """GET con rispetto di Expires / If-Modified-Since (richiesto da MET Norway).

    La cache è un file JSON {expires, last_modified, body}. Se non scaduta non
    facciamo nessuna richiesta.
    """
    cache = None
    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        cache = None
    headers = dict(kw.pop("headers", None) or {})
    if cache and cache.get("expires_ts", 0) > now_ts():
        return cache["body"], {"status": 200, "headers": {}, "from_cache": True}
    if cache and cache.get("last_modified"):
        headers["If-Modified-Since"] = cache["last_modified"]
    resp = request(url, headers=headers, **kw)
    if resp.status_code == 304 and cache:
        body = cache["body"]
    else:
        try:
            body = resp.json()
        except ValueError as e:
            raise SourceError(f"risposta non JSON: {e}", kind="parse")
    exp_ts = 0
    exp = resp.headers.get("Expires")
    if exp:
        try:
            from email.utils import parsedate_to_datetime
            exp_ts = int(parsedate_to_datetime(exp).timestamp())
        except (TypeError, ValueError):
            exp_ts = 0
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps({
            "expires_ts": exp_ts,
            "last_modified": resp.headers.get("Last-Modified") or (cache or {}).get("last_modified"),
            "body": body,
        }, separators=(",", ":")), encoding="utf-8")
    except OSError:
        pass
    return body, {"status": resp.status_code, "headers": dict(resp.headers),
                  "from_cache": resp.status_code == 304}


def get_bytes(url: str, **kw):
    resp = request(url, **kw)
    return resp.content, resp.headers.get("Content-Type", "")
