from pathlib import Path

import pytest
from model_fixtures import seed_benchmarks, seed_stocks
from streamlit.testing.v1 import AppTest

from trading_system.data.model_store import ModelStore

PROJECT = Path(__file__).resolve().parents[2]


def test_training_and_prediction_pages_use_saved_files(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    seed_stocks(tmp_path)
    seed_benchmarks(tmp_path)
    monkeypatch.setenv("STOCK_TRADING_CONFIG", str(PROJECT / "configs/config.yaml"))
    monkeypatch.setenv("STOCK_TRADING_DATA_ROOT", str(tmp_path))
    app = AppTest.from_file(str(PROJECT / "dashboard.py"), default_timeout=30).run()
    app.sidebar.radio(key="navigation").set_value("모델 학습").run()
    app.button(key="model-train").click().run()
    assert not app.exception
    assert any("실험 모델 저장 완료" in event.value for event in app.success)
    assert "NDCG@5" in list(app.dataframe[0].value["지표"])
    app.sidebar.radio(key="navigation").set_value("예측 모니터").run()
    assert len(app.dataframe[0].value) == 2
    app.button(key="model-predict").click().run()
    assert not app.exception
    assert any("예측 저장 완료" in event.value for event in app.success)
    assert "10일 예상 절대수익률" in app.dataframe[-1].value.columns
    assert len(ModelStore(tmp_path).manifests("predictions")) == 1
    app.run()
    assert len(app.dataframe[-1].value) == 5
