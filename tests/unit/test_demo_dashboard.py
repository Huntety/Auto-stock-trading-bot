from pathlib import Path

from trading_system.application.demo_dashboard import DemoDashboard
from trading_system.application.demo_jobs import (
    BacktestInputs,
    DemoJobs,
    JobKind,
    JobStatus,
    TrainingInputs,
)
from trading_system.domain.market import Market


def test_demo_job_lifecycle_and_duplicate_guard() -> None:
    time = [10.0]
    jobs = DemoJobs(clock=lambda: time[0], duration=4)
    kind = JobKind.TRAINING
    inputs = TrainingInputs("LightGBM Regressor", "최근 3년")

    assert jobs.get(kind).status is JobStatus.IDLE
    assert jobs.start(kind, inputs)
    time[0] = 12.0
    assert jobs.get(kind).progress == 50
    assert not jobs.start(kind, TrainingInputs("모멘텀 기준 모델", "최근 10년"))
    assert jobs.get(kind).inputs == inputs
    assert jobs.get(JobKind.COLLECTION).status is JobStatus.IDLE

    jobs.stop(kind)
    time[0] = 20.0
    assert jobs.get(kind).status is JobStatus.CANCELED
    assert jobs.get(kind).progress == 50
    assert jobs.start(kind, inputs)
    time[0] = 25.0
    assert jobs.get(kind).status is JobStatus.COMPLETED
    assert jobs.get(kind).progress == 100


def test_demo_backtest_uses_sample_window_capital_and_fee() -> None:
    service = DemoDashboard(Path("unused.yaml"))
    no_fee = service.backtest(BacktestInputs("모멘텀", 20, 1_000_000, 0))
    with_fee = service.backtest(BacktestInputs("모멘텀", 20, 1_000_000, 15))

    assert len(with_fee.points) == 20
    assert with_fee.points[0].equity == 1_000_000
    assert with_fee.costs > no_fee.costs
    assert with_fee.total_return < no_fee.total_return
    assert with_fee.max_drawdown <= 0
    assert with_fee.monthly_returns


def test_market_filter_and_prediction_rank_exclude_ineligible_stocks() -> None:
    service = DemoDashboard(Path("unused.yaml"))
    universe = service.universe(Market.KOSDAQ)
    predictions = service.predictions(Market.KOSDAQ)

    assert len(universe) == 3
    assert len(predictions) == 2
    assert predictions[0].rank_score > predictions[1].rank_score
    assert all(stock.market is Market.KOSDAQ for stock in predictions)
