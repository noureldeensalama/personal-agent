import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))


@pytest.fixture(autouse=True)
def _own_app_support(tmp_path, monkeypatch):
    """Every test gets its own app-support folder, never the real one."""
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path / "app-support"))
