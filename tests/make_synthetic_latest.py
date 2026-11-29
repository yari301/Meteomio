"""SOLO SVILUPPO: genera un latest.json SINTETICO (meta.synthetic=true) contro il server finto,
per provare il frontend. Non va mai in site/ né nel branch data.
Uso: python -m tests.make_synthetic_latest OUT_DIR"""
import copy
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")
os.environ.setdefault("no_proxy", "127.0.0.1,localhost")

from collector import http as http_mod   # noqa: E402
from collector import run as R            # noqa: E402
from tests.synth import FakeAPI, NOW      # noqa: E402
from tests.test_ai_pipeline import CFG, ENV, Fake, good_answer, make_input  # noqa: E402

http_mod._sleep = lambda s: None


def main(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    places = {"ai_place": "desio", "places": [
        {"id": "desio", "label": "Desio (MB)", "lat": 45.62, "lon": 9.21, "elevation_m": 200,
         "metar": ["LIML", "LIMC", "LIME"]},
        {"id": "resegone", "label": "Resegone (cima)", "lat": 45.8, "lon": 9.45, "elevation_m": 1875, "metar": []},
    ]}
    api = FakeAPI().start()
    try:
        inp, _ = make_input()
        prov = [Fake("gemini", lambda u: json.dumps(good_answer(inp)))]
        doc = R.run_cycle(copy.deepcopy(CFG), places, ENV, out, now=NOW, endpoints=api.endpoints(),
                          providers=prov, synthetic=True, log=lambda *_: None)
    finally:
        api.stop()
    print("scritto", out / "latest.json", (out / "latest.json").stat().st_size, "byte; synthetic =", doc["meta"]["synthetic"])


if __name__ == "__main__":
    main(sys.argv[1])
