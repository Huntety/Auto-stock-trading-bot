from pathlib import Path

import numpy as np
import pytest
from model_fixtures import AS_OF, DAYS, seed_benchmarks, seed_stocks

from trading_system.application.model_training import load_stock_samples, stock_feature_rows
from trading_system.application.ppo_study import PPO, Episode, fit
from trading_system.application.sequence_validation import CausalWindows
from trading_system.application.validation_service import ValidationService
from trading_system.data.types import DataError
from trading_system.domain.backtest import BacktestPolicy
from trading_system.domain.market import Market
from trading_system.domain.models import ModelPolicy
from trading_system.domain.validation import AdvancedPolicy, ValidationMethod, ValidationPolicy


def test_walkforward_advanced_models_share_test_days_and_policy_benchmarks(tmp_path: Path) -> None:
    bundle, _ = seed_stocks(tmp_path)
    seed_benchmarks(tmp_path)
    service = ValidationService(tmp_path, ModelPolicy(rounds=12), BacktestPolicy())
    settings = AdvancedPolicy(window=5, width=6, epochs=3)
    report = service.stock_study(bundle, ValidationPolicy(), 5, 2, advanced=settings)
    metrics = {(row["model"], row["metric"]): row["days"] for row in report["summary"]}
    assert metrics["LSTM", "MAE"] == metrics["Transformer", "MAE"]
    assert metrics["Transformer", "MAE"] == metrics["LightGBM Regressor", "MAE"]
    assert metrics[PPO, "단일 보유 순수익률"] == metrics["현금 정책", "단일 보유 순수익률"]
    assert metrics[PPO, "단일 보유 순수익률"] > 1
    assert all(fold["fit_seconds"] >= 0 for fold in report["folds"])
    assert report["advanced"]["window"] == 5
    with pytest.raises(DataError, match="워크포워드"):
        service.stock_study(
            bundle, ValidationPolicy(ValidationMethod.PURGED_CV), 5, 2, advanced=settings
        )


def test_hmm_realizes_same_evaluation_days_as_logistic(tmp_path: Path) -> None:
    seed_benchmarks(tmp_path)
    service = ValidationService(tmp_path, ModelPolicy(), BacktestPolicy())
    report = service.regime_study(
        Market.KOSPI, ValidationPolicy(), DAYS[20], DAYS[120], as_of=AS_OF, advanced=True
    )
    scores = {(row["model"], row["metric"]): row["days"] for row in report["summary"]}
    assert scores["Gaussian HMM", "정확도"] == scores["Logistic Regression", "정확도"]
    assert scores["Gaussian HMM", "Log loss"] > 0


def test_past_windows_ignore_every_future_feature_row(tmp_path: Path) -> None:
    bundle, _ = seed_stocks(tmp_path)
    features = stock_feature_rows(bundle)
    samples = load_stock_samples(bundle, {5}, features=features)[5]
    row = samples[20]
    control = CausalWindows(DAYS, features, AdvancedPolicy()).raw([row], ["return_5d"])
    changed = {
        key: (values if key[1] <= row.day else {"return_5d": 900_000.0})
        for key, values in features.items()
    }
    experiment = CausalWindows(DAYS, changed, AdvancedPolicy()).raw([row], ["return_5d"])
    assert np.array_equal(control, experiment, equal_nan=True)


def test_ppo_policy_learns_a_profitable_candidate_over_other_actions() -> None:
    choices = np.array([[1.0, 1, 0], [1, -1, 0], [0, 0, 0]])
    train = [Episode(choices, np.array([0.06, -0.04, 0])) for _ in range(15)]
    assert int(np.argmax(choices @ fit(train, seed=42))) == 0
