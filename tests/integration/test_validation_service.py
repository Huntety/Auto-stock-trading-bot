from pathlib import Path

import pytest
from backtest_fixtures import CODE, seed_backtest
from model_fixtures import AS_OF, DAYS, SYMBOLS, seed_benchmarks, seed_stocks

from trading_system.application.validation_service import ValidationService
from trading_system.data.repository import ParquetRepository
from trading_system.data.types import DataError, DataSet
from trading_system.domain.backtest import BacktestPolicy
from trading_system.domain.market import Market
from trading_system.domain.models import ModelPolicy
from trading_system.domain.validation import ValidationMethod, ValidationPolicy


@pytest.mark.parametrize("method", tuple(ValidationMethod))
def test_stock_comparison_uses_identical_oos_days_and_saves_results(
    tmp_path: Path,
    method: ValidationMethod,
) -> None:
    bundle, _ = seed_stocks(tmp_path)
    seed_benchmarks(tmp_path)
    service = ValidationService(tmp_path, ModelPolicy(rounds=20), BacktestPolicy())
    report = service.stock_study(
        bundle, ValidationPolicy(method), 5, 2, ablated=frozenset({"daily_range"})
    )
    scores = {(row["model"], row["metric"]): row for row in report["summary"]}
    days = sum(len(fold["test"]) for fold in report["folds"])
    rank = scores["LightGBM LambdaRank", "NDCG@2"]
    assert rank["days"] == days and rank["observations"] == 5 * days
    assert rank["value"] > 0.95
    model = scores["LightGBM Regressor", "MAE"]
    median = scores["학습 중앙값", "MAE"]
    assert model["days"] == median["days"] == days
    assert model["value"] < median["value"]
    assert scores["KOSPI", "평균 선행수익률"]["days"] == days
    assert scores["KOSDAQ", "평균 선행수익률"]["days"] == days
    assert scores["동일 비중", "평균 선행수익률"]["days"] == days
    assert report["folds"][0]["features"]["특징 제외"] == ["return_5d"]
    assert list(service.recent()) == [report["id"]]
    if method is ValidationMethod.PURGED_CV:
        assert any(fold["future_training_days"] and fold["embargoed"] for fold in report["folds"])
    else:
        assert all(not fold["future_training_days"] for fold in report["folds"])


def test_replay_compares_costs_and_exposure_on_same_validation_segments(tmp_path: Path) -> None:
    bundle, _ = seed_stocks(tmp_path)
    seed_backtest(tmp_path)
    repo = ParquetRepository(tmp_path / "toss")
    sample = repo.preview(DataSet.RAW_PRICE, CODE, limit=500)
    for symbol in SYMBOLS:
        repo.upsert(DataSet.RAW_PRICE, symbol, sample)
    service = ValidationService(tmp_path, ModelPolicy(rounds=20), BacktestPolicy())
    result = service.stock_study(bundle, ValidationPolicy(), 5, 2, replay=True)
    scenarios = {(row["scenario"], row["model"]): row for row in result["sensitivity"]}
    assert len(scenarios) == 12
    base = scenarios["기본", "LightGBM LambdaRank"]
    cost = scenarios["수수료·슬리피지 2배", "LightGBM LambdaRank"]
    risk = scenarios["총노출 절반", "LightGBM LambdaRank"]
    assert base["fills"] > 0 and base["fees"] > 0 and base["slippage"] > 0
    assert cost["fees"] > base["fees"] and cost["slippage"] > base["slippage"]
    assert risk["policy"]["max_exposure_pct"] * 2 == base["policy"]["max_exposure_pct"]
    assert base["start"] == cost["start"] == risk["start"]
    assert base["end"] == cost["end"] == risk["end"]
    assert "excess_KOSPI" in base


def test_preview_cannot_enter_validation_and_market_models_use_same_dates(tmp_path: Path) -> None:
    preview, _ = seed_stocks(tmp_path, training=False)
    seed_benchmarks(tmp_path)
    service = ValidationService(tmp_path, ModelPolicy(), BacktestPolicy())
    with pytest.raises(DataError, match="통과한 특징"):
        service.stock_study(preview, ValidationPolicy(), 5, 3)
    assert not service.recent()
    study = service.regime_study(Market.KOSPI, ValidationPolicy(), DAYS[20], DAYS[120], as_of=AS_OF)
    accuracy = [row for row in study["summary"] if row["metric"] == "정확도"]
    assert {row["model"] for row in accuracy} == {
        "Logistic Regression",
        "20일 규칙 기준",
        "학습 다수 클래스",
    }
    assert len({row["days"] for row in accuracy}) == 1
    assert all(not fold["future_training_days"] for fold in study["folds"])
