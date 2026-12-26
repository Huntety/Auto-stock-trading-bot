from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from trading_system.infrastructure.live_store import LiveStore

PROJECT = Path(__file__).resolve().parents[2]


def test_live_screen_emergency_stop_persists_after_restart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STOCK_TRADING_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("STOCK_TRADING_HOME", str(tmp_path))
    monkeypatch.delenv("TOSS_CLIENT_ID", raising=False)
    monkeypatch.delenv("TOSS_CLIENT_SECRET", raising=False)
    app = AppTest.from_file(str(PROJECT / "dashboard.py"), default_timeout=25).run()
    app.sidebar.radio(key="navigation").set_value("실전 거래").run()
    app.button(key="live-stop").click().run()
    assert app.button(key="live-enable").disabled
    assert LiveStore(tmp_path / "live/state.sqlite3").stopped()
    assert not (tmp_path / "paper/state.sqlite3").exists()
    reopened = AppTest.from_file(str(PROJECT / "dashboard.py"), default_timeout=25).run()
    reopened.sidebar.radio(key="navigation").set_value("실전 거래").run()
    assert not reopened.exception
    assert reopened.button(key="live-stop").disabled
    assert any("중지가 저장" in message.value for message in reopened.info)
