import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from collector import http as http_mod  # noqa: E402
from tests.synth import FakeAPI  # noqa: E402


@pytest.fixture(autouse=True)
def _no_proxy_no_sleep(monkeypatch):
    # il proxy dell'ambiente non deve intercettare 127.0.0.1; i retry non devono aspettare davvero
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.setattr(http_mod, "_sleep", lambda s: None)


@pytest.fixture
def api():
    a = FakeAPI().start()
    yield a
    a.stop()
