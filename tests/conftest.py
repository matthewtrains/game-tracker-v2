import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gametracker import create_app  # noqa: E402


@pytest.fixture
def make_app(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_DIR", str(tmp_path / "demo-scratch"))

    def factory(**config):
        cfg = {"DATA_DIR": str(tmp_path / "data"), "HLTB_AUTO": False, "DEMO_MODE": False, "RAWG_API_KEY": ""}
        cfg.update(config)
        app = create_app(cfg)
        app.testing = True
        return app
    return factory


@pytest.fixture
def client(make_app):
    return make_app().test_client()
