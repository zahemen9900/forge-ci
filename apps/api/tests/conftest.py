import os

import pytest


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.startswith("FORGE_CI_"):
            monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)
