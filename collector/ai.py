"""Livello AI: interpreta il consenso statistico, non produce dati.

Regole (dal capitolato):
- I numeri li calcola il codice; l'AI pesa, spiega, guarda le immagini.
- Output SOLO JSON validato. Ogni numero nei testi deve comparire nell'input.
- Provider astratto: Gemini -> Groq -> OpenRouter, con timeout, retry/backoff e cooldown su 429.
- Al massimo UNA generazione riuscita per ciclo. I fallback scattano solo su errori
  (rete, 429, 5xx, auth, modello assente); un output non valido NON provoca un secondo
  tentativo: il verdetto viene scartato e l'app mostra il consenso statistico.

I limiti gratuiti dei provider cambiano spesso (la tabella ufficiale Gemini non è
pubblicata nella pagina docs): per questo il modello Gemini viene scelto a runtime da
ListModels e ogni 429 mette il provider in cooldown.
"""
from __future__ import annotations

import base64
import json
import os
import re
import time
from datetime import datetime

from . import http
from .http import SourceError
from .util import TZ, now_ts, numbers_in

WINDOW_KEYS = ("3h", "24h", "72h", "7d")
MAX_TEXT = 260

SYSTEM_PROMPT = """Sei un meteorologo che interpreta un riepilogo statistico di più fonti meteo.
REGOLE:
1. Usa SOLO i dati nell'input JSON. Non inventare valori. Se cito un numero lo copio identico dall'input; altrimenti uso parole.
2. Se i dati non bastano per una finestra, scrivi "incerto" in quella finestra.
3. Il campo "rain" di ogni finestra dice quante fonti prevedono pioggia (yes) e quante no (no): è un ACCORDO tra modelli, non una probabilità calibrata.
4. Valuta quale fonte è più credibile in questo momento usando "reliability" (errori storici) e "obs" (osservazioni reali). Se la storia è insufficiente, dillo.
5. Rispondi in italiano, frasi brevi, senza consigli generici.
6. Rispondi SOLO con un oggetto JSON, senza testo prima o dopo, con ESATTAMENTE questo schema:
{"incerto": bool, "confidenza": 0-100,
 "verdetto": {"3h": str, "24h": str, "72h": str, "7d": str},
 "probabilita": {"pioggia": {"3h": 0-100|null, "24h": ..., "72h": ..., "7d": ...},
                 "temporale": {...stesse chiavi...}, "neve": {...stesse chiavi...}},
 "fonte_piu_credibile": {"id": "<id fonte presente in input>"|null, "motivo": "max 2 frasi"},
 "avvisi": [str, ...max 5]}
Le probabilità sono tue stime intere 0-100 (null se non stimabili). Eventuali immagini radar/satellite allegate servono a confermare o smentire il consenso."""


class AIError(Exception):
    def __init__(self, message: str, kind: str = "error"):
        super().__init__(message)
        self.kind = kind


# --------------------------------------------------------------------------- input

def _blk(b: dict | None, keys=("c", "lo", "hi", "n")):
    return None if not b else {k: b[k] for k in keys if k in b}


def build_input(place: dict, now: int, cons: dict, obs: dict | None, reliability: list[dict],
                status: list[dict]) -> dict:
    """Riepilogo compatto. Niente coordinate né nome reale del luogo (privacy verso i provider)."""
    wins = {}
    for wk in WINDOW_KEYS:
        w = cons["windows"].get(wk)
        if not w:
            continue
        v = w["vars"]
        d = {k: _blk(v.get(k)) for k in ("temp_mean", "temp_min", "temp_max", "precip_sum", "snow_sum",
                                         "gust_max", "wind_max", "cloud_mean", "fzl_mean", "cape_max")
             if v.get(k)}
        r = w.get("rain")
        if r:
            d["rain"] = {"yes": len(r["yes"]), "no": len(r["no"]), "yes_src": r["yes"], "no_src": r["no"],
                         "soglia_mm": r["threshold_mm"]}
        d["accordo_0_1"] = w.get("agreement")
        wins[wk] = d
    rel = {}
    for row in reliability[:8]:
        b = row["buckets"].get("mid") or row["buckets"].get("short") or {}
        if b:
            rel[row["id"]] = {"n": b.get("n"), "mae_temp": b.get("mae_temp"), "mae_vento": b.get("mae_wind"),
                              "acc_pioggia": (b.get("rain") or {}).get("bal_acc"), "peso": b.get("weight")}
    ok = list(cons.get("sources", []))
    failed = [{"id": s["id"], "causa": s["error_kind"]} for s in status
              if not s["ok"] and s.get("role") == "forecast"]
    return {
        "luogo": {"etichetta": place.get("label", "luogo"), "quota_m": place.get("elevation_m")},
        "ora_locale": datetime.fromtimestamp(now, tz=TZ).strftime("%Y-%m-%d %H:%M"),
        "osservazioni": ({k: obs.get(k) for k in ("temp", "wind", "gust", "raining", "wx", "kind")}
                         if obs else None),
        "finestre": wins,
        "divergenze": [d["text"] for d in cons.get("divergences", [])[:6]],
        "affidabilita_storica": rel or "storico insufficiente",
        "fonti_ok": ok, "fonti_non_disponibili": failed,
    }


# --------------------------------------------------------------------------- validazione

def _sentences(text: str) -> int:
    return len([s for s in re.split(r"[.!?]+(?:\s|$)", text.strip()) if s.strip()])


def validate(obj, allowed_numbers: set[str], source_ids: set[str]) -> list[str]:
    errs: list[str] = []
    if not isinstance(obj, dict):
        return ["radice non è un oggetto"]
    if not isinstance(obj.get("incerto"), bool):
        errs.append("incerto: bool mancante")
    c = obj.get("confidenza")
    if not isinstance(c, int) or isinstance(c, bool) or not 0 <= c <= 100:
        errs.append("confidenza: intero 0-100 richiesto")
    texts: list[str] = []
    v = obj.get("verdetto")
    if not isinstance(v, dict) or set(v) != set(WINDOW_KEYS):
        errs.append("verdetto: servono esattamente le chiavi 3h,24h,72h,7d")
    else:
        for k in WINDOW_KEYS:
            if not isinstance(v[k], str) or not v[k].strip() or len(v[k]) > MAX_TEXT:
                errs.append(f"verdetto.{k}: testo non valido")
            else:
                texts.append(v[k])
    p = obj.get("probabilita")
    if not isinstance(p, dict) or set(p) != {"pioggia", "temporale", "neve"}:
        errs.append("probabilita: servono pioggia, temporale, neve")
    else:
        for kind, d in p.items():
            if not isinstance(d, dict) or set(d) != set(WINDOW_KEYS):
                errs.append(f"probabilita.{kind}: chiavi finestre errate")
                continue
            for k, val in d.items():
                if val is not None and (not isinstance(val, int) or isinstance(val, bool) or not 0 <= val <= 100):
                    errs.append(f"probabilita.{kind}.{k}: intero 0-100 o null")
    f = obj.get("fonte_piu_credibile")
    if not isinstance(f, dict) or set(f) != {"id", "motivo"}:
        errs.append("fonte_piu_credibile: servono id e motivo")
    else:
        if f["id"] is not None and f["id"] not in source_ids:
            errs.append(f"fonte_piu_credibile.id sconosciuto: {f['id']}")
        if not isinstance(f["motivo"], str) or _sentences(f["motivo"]) > 2 or len(f["motivo"]) > 400:
            errs.append("fonte_piu_credibile.motivo: max 2 frasi")
        else:
            texts.append(f["motivo"])
    a = obj.get("avvisi")
    if not isinstance(a, list) or len(a) > 5 or any(not isinstance(x, str) or len(x) > MAX_TEXT for x in a):
        errs.append("avvisi: lista di max 5 stringhe")
    else:
        texts.extend(a)
    extra = set(obj) - {"incerto", "confidenza", "verdetto", "probabilita", "fonte_piu_credibile", "avvisi"}
    if extra:
        errs.append(f"chiavi non previste: {sorted(extra)}")
    for t in texts:
        bad = sorted(n for n in numbers_in(t) if n not in allowed_numbers)
        if bad:
            errs.append(f"numeri non presenti nell'input: {bad} in «{t[:60]}»")
    return errs


def crosscheck(ai: dict, cons: dict) -> list[str]:
    """Segnala quando le probabilità AI contraddicono nettamente l'accordo tra modelli."""
    notes = []
    for wk in ("3h", "24h", "72h"):
        r = (cons["windows"].get(wk) or {}).get("rain")
        pr = ai["probabilita"]["pioggia"].get(wk)
        if not r or pr is None:
            continue
        if pr >= 70 and r["frac_yes"] == 0:
            notes.append(f"{wk}: l'AI stima pioggia alta ma nessuna fonte la prevede")
        elif pr <= 20 and r["frac_yes"] >= 0.75:
            notes.append(f"{wk}: l'AI stima pioggia bassa ma quasi tutte le fonti la prevedono")
    return notes


def extract_json(text: str):
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.S)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        i, j = t.find("{"), t.rfind("}")
        if i != -1 and j > i:
            return json.loads(t[i:j + 1])
        raise


# --------------------------------------------------------------------------- provider

class Provider:
    name = "base"
    vision = False

    def __init__(self, api_key: str | None, timeout: float = 60):
        self.api_key = api_key
        self.timeout = timeout

    def configured(self) -> bool:
        return bool(self.api_key)

    def generate(self, system: str, user: str, images: list[dict] | None = None) -> tuple[str, str]:
        """Ritorna (testo, modello_usato). Solleva AIError(kind=...)."""
        raise NotImplementedError

    def _call(self, *a, **kw):
        try:
            return http.request(*a, retries=1, backoff=2.0, timeout=self.timeout, **kw)
        except SourceError as e:
            kind = {"rate_limit": "rate_limit", "auth": "auth", "not_found": "model",
                    "timeout": "timeout", "network": "network", "server": "server"}.get(e.kind, "error")
            raise AIError(f"{self.name}: {e}", kind=kind)


def choose_gemini_models(models_json: dict, limit: int = 2) -> list[str]:
    """Dai ListModels sceglie fino a `limit` candidati: flash-lite, poi flash; stabili prima
    dei preview; versione più alta prima. Esclude immagini/audio/live/embedding."""
    bad = ("image", "tts", "live", "embedding", "audio", "robotics", "computer", "veo", "imagen",
           "learnlm", "aqa", "gemma", "omni")
    cands = []
    for m in models_json.get("models", []):
        name = m.get("name", "").replace("models/", "")
        if not name.startswith("gemini-") or "flash" not in name:
            continue
        if any(b in name for b in bad):
            continue
        if "generateContent" not in (m.get("supportedGenerationMethods") or []):
            continue
        ver = re.match(r"gemini-(\d+(?:\.\d+)?)", name)
        v = float(ver.group(1)) if ver else 0.0
        lite = "lite" in name
        preview = "preview" in name or "exp" in name
        cands.append((0 if lite else 1, 1 if preview else 0, -v, name))
    cands.sort()
    return [c[3] for c in cands[:limit]]


class GeminiProvider(Provider):
    name = "gemini"
    vision = True
    BASE = "https://generativelanguage.googleapis.com/v1beta"

    def _headers(self):
        return {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}

    def models(self) -> list[str]:
        resp = self._call(f"{self.BASE}/models", params={"pageSize": 200}, headers=self._headers())
        return choose_gemini_models(resp.json())

    def generate(self, system, user, images=None):
        errors = []
        for model in self.models():
            parts = [{"text": user}]
            for im in images or []:
                parts.append({"inline_data": {"mime_type": im["mime"], "data": im["b64"]}})
            body = {"systemInstruction": {"parts": [{"text": system}]},
                    "contents": [{"role": "user", "parts": parts}],
                    "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json",
                                         "maxOutputTokens": 1800}}
            try:
                resp = self._call(f"{self.BASE}/models/{model}:generateContent", method="POST",
                                  headers=self._headers(), json_body=body)
            except AIError as e:
                if e.kind in ("model",):
                    errors.append(f"{model}: {e}")
                    continue
                if e.kind == "rate_limit" and errors:
                    raise AIError("; ".join(errors + [str(e)]), kind="rate_limit")
                raise
            j = resp.json()
            if (j.get("promptFeedback") or {}).get("blockReason"):
                raise AIError(f"gemini: bloccato ({j['promptFeedback']['blockReason']})", kind="blocked")
            try:
                text = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"])
            except (KeyError, IndexError, TypeError):
                raise AIError("gemini: risposta senza testo", kind="bad_response")
            return text, model
        raise AIError("gemini: nessun modello utilizzabile (" + "; ".join(errors) + ")", kind="model")


class _OpenAICompat(Provider):
    BASE = ""
    PREFER: tuple[str, ...] = ()
    EXTRA_HEADERS: dict = {}

    def _headers(self):
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json",
                **self.EXTRA_HEADERS}

    def pick_model(self) -> str:
        raise NotImplementedError

    def generate(self, system, user, images=None):
        model = self.pick_model()
        body = {"model": model, "temperature": 0.1, "max_tokens": 1500,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "response_format": {"type": "json_object"}}
        try:
            resp = self._call(f"{self.BASE}/chat/completions", method="POST",
                              headers=self._headers(), json_body=body)
        except AIError as e:
            if e.kind == "error" and "response_format" in str(e).lower():
                body.pop("response_format")
                resp = self._call(f"{self.BASE}/chat/completions", method="POST",
                                  headers=self._headers(), json_body=body)
            else:
                raise
        try:
            return resp.json()["choices"][0]["message"]["content"] or "", model
        except (KeyError, IndexError, TypeError, ValueError):
            raise AIError(f"{self.name}: risposta senza contenuto", kind="bad_response")


class GroqProvider(_OpenAICompat):
    name = "groq"
    BASE = "https://api.groq.com/openai/v1"
    # Candidati NON confermati da una chiamata reale: la scelta avviene sempre contro
    # l'elenco /models restituito dall'API. Se nessuno è presente, il provider fallisce
    # in modo esplicito (kind=model) e si passa al successivo.
    PREFER = ("openai/gpt-oss-120b", "openai/gpt-oss-20b", "llama-3.3-70b-versatile")

    def pick_model(self):
        resp = self._call(f"{self.BASE}/models", headers=self._headers())
        ids = {m.get("id") for m in resp.json().get("data", [])}
        for p in self.PREFER:
            if p in ids:
                return p
        raise AIError("groq: nessuno dei modelli previsti è disponibile", kind="model")


class OpenRouterProvider(_OpenAICompat):
    name = "openrouter"
    BASE = "https://openrouter.ai/api/v1"
    PREFER = ("gpt-oss", "llama", "qwen", "gemma", "mistral", "deepseek")
    EXTRA_HEADERS = {"X-Title": "MeteoMio"}

    def pick_model(self):
        resp = self._call(f"{self.BASE}/models", headers=self._headers())
        free = []
        for m in resp.json().get("data", []):
            mid = m.get("id", "")
            outs = (m.get("architecture") or {}).get("output_modalities") or ["text"]
            if mid.endswith(":free") and "text" in outs:
                free.append(mid)
        for p in self.PREFER:
            for mid in free:
                if p in mid:
                    return mid
        if free:
            return free[0]
        raise AIError("openrouter: nessun modello :free disponibile", kind="model")


def default_providers(env=None, timeout: float = 60) -> list[Provider]:
    env = env if env is not None else os.environ
    return [GeminiProvider(env.get("GEMINI_API_KEY"), timeout),
            GroqProvider(env.get("GROQ_API_KEY"), timeout),
            OpenRouterProvider(env.get("OPENROUTER_API_KEY"), timeout)]


# --------------------------------------------------------------------------- orchestrazione

COOLDOWN_429_S = 1800


def run_ai(ai_input: dict, images: list[dict], providers: list[Provider], state: dict,
           now: int | None = None) -> dict:
    now = now or now_ts()
    cool = state.setdefault("ai_cooldown", {})
    user = "INPUT:\n" + json.dumps(ai_input, ensure_ascii=False, separators=(",", ":"))
    allowed = numbers_in(user)
    source_ids = set(ai_input.get("fonti_ok", []))
    attempts: list[dict] = []
    for p in providers:
        if not p.configured():
            attempts.append({"provider": p.name, "esito": "chiave assente"})
            continue
        if cool.get(p.name, 0) > now:
            attempts.append({"provider": p.name, "esito": "in cooldown dopo 429"})
            continue
        t0 = time.monotonic()
        try:
            text, model = p.generate(SYSTEM_PROMPT, user, images if p.vision else None)
        except AIError as e:
            attempts.append({"provider": p.name, "esito": f"{e.kind}: {str(e)[:160]}"})
            if e.kind == "rate_limit":
                cool[p.name] = now + COOLDOWN_429_S
            continue
        took = int((time.monotonic() - t0) * 1000)
        try:
            obj = extract_json(text)
        except (json.JSONDecodeError, ValueError):
            return {"status": "output_non_valido", "provider": p.name, "model": model, "took_ms": took,
                    "errors": ["la risposta non è JSON"], "attempts": attempts, "result": None}
        errs = validate(obj, allowed, source_ids)
        if errs:
            return {"status": "output_non_valido", "provider": p.name, "model": model, "took_ms": took,
                    "errors": errs[:6], "attempts": attempts, "result": None}
        return {"status": "ok", "provider": p.name, "model": model, "took_ms": took,
                "used_images": bool(images and p.vision), "attempts": attempts, "result": obj}
    return {"status": "non_disponibile", "provider": None, "attempts": attempts, "result": None,
            "errors": ["nessun provider AI ha risposto"]}


def encode_image(png_bytes: bytes, mime: str = "image/png") -> dict:
    return {"mime": mime, "b64": base64.b64encode(png_bytes).decode("ascii")}
