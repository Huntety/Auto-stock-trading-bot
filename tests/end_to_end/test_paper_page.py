from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from trading_system.application.paper_broker import PaperBroker
from trading_system.domain.paper import PaperPolicy
from trading_system.domain.trading import Side

PROJECT = Path(__file__).resolve().parents[2]


def test_paper_orders_and_balances_are_visible_after_dashboard_reopen(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STOCK_TRADING_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("STOCK_TRADING_CONFIG", str(PROJECT / "configs/config.yaml"))
    script = str(PROJECT / "dashboard.py")
    app = AppTest.from_file(script, default_timeout=25).run()
    app.sidebar.radio(key="navigation").set_value("모의투자").run()
    app.button(key="paper-practice-apply").click().run()
    app.button(key="paper-submit").click().run()
    assert not app.exception
    assert any("주문과 잔고 저장 완료" in item.value for item in app.success)
    app = AppTest.from_file(script, default_timeout=25).run()
    app.sidebar.radio(key="navigation").set_value("모의투자").run()
    app.button(key="paper-reconcile").click().run()
    assert not app.exception
    assert any("체결 1건 · 보유 1종목" in item.value for item in app.success)
    app.selectbox(key="paper-side-practice").set_value(Side.SELL)
    app.button(key="paper-practice-apply").click().run()
    app.selectbox(key="paper-side-practice").set_value(Side.SELL)
    app.button(key="paper-submit").click().run()
    broker = PaperBroker(tmp_path / "paper/practice.sqlite3", PaperPolicy())
    assert broker.reconcile() == (2, 0)
    assert not (tmp_path / "paper/state.sqlite3").exists()
