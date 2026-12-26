from pathlib import Path

import pytest
from model_fixtures import seed_benchmarks, seed_stocks
from streamlit.testing.v1 import AppTest

from trading_system.data.model_store import read_json

PROJECT = Path(__file__).resolve().parents[2]


def test_advanced_study_page_saves_models_and_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_stocks(tmp_path)
    seed_benchmarks(tmp_path)
    monkeypatch.setenv("STOCK_TRADING_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("STOCK_TRADING_CONFIG", str(PROJECT / "configs/config.yaml"))
    app = AppTest.from_file(str(PROJECT / "dashboard.py"), default_timeout=30).run()
    app.sidebar.radio(key="navigation").set_value("검증·비교").run()
    app.checkbox(key="study-advanced").check().run()
    app.number_input(key="advanced-epochs").set_value(2)
    app.button(key="validation-run").click().run()
    assert not app.exception
    (path,) = (tmp_path / "validation").glob("*.json")
    report = read_json(path)
    assert report["advanced"]["epochs"] == 2
    summary = {row["model"] for row in report["summary"]}
    assert {"LSTM", "Transformer", "PPO-Clip 정책", "KOSPI"} <= summary
    assert len(app.get("vega_lite_chart")) == 1
