from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from model_fixtures import AS_OF, DAYS, HORIZONS, PREDICT_DAY, SYMBOLS, seed_benchmarks, seed_stocks

from trading_system.application.market_models import SIGNAL_TIME, benchmark_bars, rule_regime
from trading_system.application.model_service import ModelService
from trading_system.application.model_training import Sample, time_split
from trading_system.data.model_store import ModelStore, research_bundles
from trading_system.data.types import KST, DataError, DataSet
from trading_system.domain.market import Market
from trading_system.domain.models import ModelPolicy


def test_validation_holds_out_whole_dates_and_purges_unavailable_targets() -> None:
    policy = ModelPolicy(min_train_days=3, min_test_days=2)
    days = DAYS[:12]
    cutoff = datetime.combine(days[9], SIGNAL_TIME, KST)
    samples = [
        Sample(
            day,
            day + timedelta(days=1),
            datetime.combine(day + timedelta(days=1), SIGNAL_TIME, KST),
            {"x": 1.0},
            0.0,
        )
        for day in days
    ]
    samples[3] = replace(samples[3], known_at=cutoff)
    samples[4] = replace(samples[4], exit_day=days[9])
    split = time_split(list(reversed(samples)) * 2, policy, SIGNAL_TIME, name="fixture")
    assert split.first_test == days[9]
    assert split.purged >= 4
    assert {row.day for row in split.test} == set(days[9:])
    assert all(
        row.day < split.first_test and row.exit_day < split.first_test and row.known_at < cutoff
        for row in split.train
    )


def test_native_rank_regressors_registry_and_prediction_reload(tmp_path: Path) -> None:
    source, future = seed_stocks(tmp_path)
    service = ModelService(tmp_path, ModelPolicy(rounds=30))
    first = service.train_stocks(source, HORIZONS)
    second = service.train_stocks(source, HORIZONS)
    store = ModelStore(tmp_path)
    saved = store.manifests("experiments")
    assert [item["id"] for item in saved] == [second["id"], first["id"]]
    assert saved[1]["stage"] == "experiment"
    assert saved[1]["parts"]["rank"]["metrics"]["NDCG@5"] > 0.99
    assert saved[1]["parts"]["rank"]["split"]["purged_rows"] > 0
    for horizon in HORIZONS:
        part = saved[1]["parts"][f"return_{horizon}"]
        assert part["metrics"]["MAE"] < part["metrics"]["중앙값 MAE"]
        assert part["split"]["train_end"] < part["split"]["test_start"]
    result = ModelService(tmp_path, ModelPolicy()).predict_stocks(first["id"], future, PREDICT_DAY)
    assert result["source"]["complete_universe"]
    rows = result["rows"]
    assert [row["symbol"] for row in rows] == list(reversed(SYMBOLS))
    assert [row["rank"] for row in rows] == list(range(1, 6))
    assert rows[0]["top_percent"] == 0.2
    assert set(rows[0]["returns"]) == {"3", "5", "10"}
    assert store.manifests("predictions")[0]["model_id"] == first["id"]
    with pytest.raises(DataError, match="동일한 가격"):
        service.predict_stocks(
            first["id"], replace(future, price_basis=DataSet.ADJUSTED_PRICE), PREDICT_DAY
        )
    with pytest.raises(DataError, match="확정된 날짜 이후"):
        service.predict_stocks(first["id"], source, DAYS[20])
    preview = replace(future, price_preview=True, verified_universe=False)
    preview_run = service.predict_stocks(first["id"], preview, PREDICT_DAY)
    assert preview_run["source"]["preview"]
    assert all(row["rank"] is None and row["top_percent"] is None for row in preview_run["rows"])


def test_preview_is_ineligible_and_does_not_publish_partial_run(tmp_path: Path) -> None:
    source, _ = seed_stocks(tmp_path, training=False)
    service = ModelService(tmp_path, ModelPolicy())
    assert not research_bundles(tmp_path, training_only=True)
    with pytest.raises(DataError, match="통과한 특징"):
        service.train_stocks(source, HORIZONS)
    assert not service.store.manifests("experiments")
    assert not list((tmp_path / "models/experiments").iterdir())


def test_logistic_regime_predicts_normalized_probabilities(tmp_path: Path) -> None:
    seed_benchmarks(tmp_path)
    market = Market.KOSPI
    policy = ModelPolicy()
    service = ModelService(tmp_path, policy)
    rule = rule_regime(benchmark_bars(tmp_path, market), policy, AS_OF)
    assert rule and rule["session"] == PREDICT_DAY and "probabilities" not in rule
    trained = service.train_market(market, DAYS[20], DAYS[100], as_of=AS_OF)
    part = trained["parts"]["regime"]
    assert part["metrics"]["정확도"] > part["metrics"]["다수 클래스 정확도"]
    assert part["split"]["purged_rows"] > 0
    result = service.predict_market(trained["id"], PREDICT_DAY, as_of=AS_OF)
    probabilities = result["rows"][0]["probabilities"]
    assert set(probabilities) == {"UP", "SIDEWAYS", "DOWN"}
    assert sum(probabilities.values()) == pytest.approx(1)
    unavailable = datetime.combine(PREDICT_DAY, SIGNAL_TIME, KST) - timedelta(seconds=1)
    with pytest.raises(DataError, match="시각까지 수집된"):
        service.predict_market(trained["id"], PREDICT_DAY, as_of=unavailable)
