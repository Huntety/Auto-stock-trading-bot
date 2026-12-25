from pathlib import Path

import pytest
from model_fixtures import seed_benchmarks, seed_stocks
from streamlit.testing.v1 import AppTest

from trading_system.data.model_store import read_json
from trading_system.domain.validation import ValidationMethod

PROJECT = Path(__file__).resolve().parents[2]


def test_validation_page_runs_both_methods_and_reopens_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed_benchmarks(tmp_path)
    seed_stocks(tmp_path)
    monkeypatch.setenv("STOCK_TRADING_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("STOCK_TRADING_CONFIG", str(PROJECT / "configs/config.yaml"))
    app = AppTest.from_file(str(PROJECT / "dashboard.py"), default_timeout=30).run()
    app.sidebar.radio(key="navigation").set_value("검증·비교").run()
    app.button(key="validation-run").click().run()
    assert not app.exception
    (report,) = (tmp_path / "validation").glob("*.json")
    first = read_json(report)
    assert first["settings"]["method"] == ValidationMethod.WALK_FORWARD
    assert "NDCG@5" in set(app.dataframe[0].value["지표"])
    assert any(header.value == "폴드와 라벨 제외" for header in app.subheader)
    assert len(app.get("vega_lite_chart")) == 1
    app.selectbox(key="study-method").set_value(ValidationMethod.PURGED_CV).run()
    app.button(key="validation-run").click().run()
    assert not app.exception
    reports = [read_json(path) for path in (tmp_path / "validation").glob("*.json")]
    assert {result["settings"]["method"] for result in reports} == {
        ValidationMethod.WALK_FORWARD,
        ValidationMethod.PURGED_CV,
    }
    app.selectbox(key="study-report").set_value(first["id"]).run()
    assert not app.exception
    assert any("워크포워드 · 종목" in item.value for item in app.caption)
