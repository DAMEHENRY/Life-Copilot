from pathlib import Path

import pytest

from scripts import copilot


@pytest.fixture(autouse=True)
def isolate_local_optional_stores(monkeypatch):
    monkeypatch.setattr(copilot, "DEEPSEEK_HARNESS_SESSIONS_DIR", Path("/nonexistent/deepseek-harness"))
    monkeypatch.setattr(copilot, "OPENCODE_DB_PATH", Path("/nonexistent/opencode.db"))
