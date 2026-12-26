from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from threading import Event

from trading_system.application.close_capture import (
    capture_close,
    captured_repository,
    prepare_captured_training,
)
from trading_system.data.model_store import ResearchBundle
from trading_system.data.toss_provider import TossDataProvider
from trading_system.data.types import KST, DataRow, DataSet, DateSpan
from trading_system.data.universe_files import UniverseStore, atomic_json
from trading_system.domain.market import Instrument, Market, TradingStatus
from trading_system.domain.trading import RunMode
from trading_system.domain.universe import (
    UniversePolicy,
    UniverseReason,
    UniverseRow,
    UniverseSnapshot,
)
from trading_system.infrastructure.settings import Settings, StrategySettings

DAY = date(2025, 1, 6)
POLICY = UniversePolicy()


def bar(day: date, *, minute: int = 32, hour: int = 20) -> DataRow:
    stamp = datetime.combine(day, time(hour, minute), KST)
    return {
        "key": day.isoformat(),
        "session": day,
        "source": "fixture",
        "available_at": stamp,
        "collected_at": stamp,
        "open": Decimal(1000),
        "high": Decimal(1010),
        "low": Decimal(990),
        "close": Decimal(1000),
        "volume": 10000,
    }


class CloseFeed(TossDataProvider):
    def __init__(self) -> None:
        self.requests: list[tuple[str, DataSet]] = []

    def benchmark(self, market: Market, span: DateSpan, stop: Event) -> Iterator[list[DataRow]]:
        yield [bar(DAY)]

    def fetch(
        self, instrument: Instrument, dataset: DataSet, span: DateSpan, stop: Event
    ) -> Iterator[list[DataRow]]:
        self.requests.append((instrument.symbol, dataset))
        if dataset is DataSet.RAW_PRICE:
            yield [bar(DAY, hour=21, minute=0) if instrument.symbol == "000002" else bar(DAY)]
        else:
            row = bar(DAY)
            yield [
                {
                    key: row[key]
                    for key in ("key", "session", "source", "available_at", "collected_at")
                }
            ]


def snapshot(*, preliminary: bool) -> UniverseSnapshot:
    return UniverseSnapshot(
        DAY.replace(day=1),
        date(2024, 12, 30),
        date(2024, 12, 1),
        "fixture",
        preliminary,
        POLICY,
        (
            UniverseRow(
                Market.KOSPI, "000001", "A", UniverseReason.SELECTED, status=TradingStatus.ACTIVE
            ),
            UniverseRow(
                Market.KOSDAQ, "000002", "B", UniverseReason.SELECTED, status=TradingStatus.ACTIVE
            ),
        ),
    )


def test_capture_uses_preview_and_keeps_only_rows_received_before_signal(tmp_path: Path) -> None:
    settings = Settings(RunMode.BACKTEST, tmp_path, StrategySettings((3, 5, 10), 3, 10))
    UniverseStore(tmp_path / "universe").save(snapshot(preliminary=True))
    feed = CloseFeed()
    start = datetime.combine(DAY, time(20, 30), KST)
    first = capture_close(settings, feed, clock=lambda: start)
    assert first["outcome"] == "partial-capture"
    assert first["coverage"] == {DataSet.RAW_PRICE.value: 1, DataSet.FLOW.value: 2}
    repo = captured_repository(tmp_path)
    assert repo.sessions(DataSet.RAW_PRICE, "000002") == set()
    assert repo.sessions(DataSet.RAW_PRICE, "000001") == {DAY}
    feed.requests.clear()
    capture_close(settings, feed, clock=lambda: start)
    assert feed.requests == [("000002", DataSet.RAW_PRICE)]
    assert capture_close(settings, feed, clock=lambda: start.replace(hour=21))["outcome"] == (
        "outside-capture-window"
    )


def test_training_waits_for_verified_universe_and_deposits_one_bundle(tmp_path: Path) -> None:
    settings = Settings(RunMode.BACKTEST, tmp_path, StrategySettings((3, 5, 10), 3, 10))
    store = UniverseStore(tmp_path / "universe")
    store.save(snapshot(preliminary=True))
    atomic_json(tmp_path / "operations/close-capture" / f"{DAY}.json", {"session": DAY})
    repo = captured_repository(tmp_path)
    days = [day for offset in range(25) if (day := DAY + timedelta(days=offset)).weekday() < 5]
    for market, symbol in ((Market.KOSPI, "000001"), (Market.KOSDAQ, "000002")):
        repo.upsert(DataSet.BENCHMARK, market.value, [bar(d) for d in days])
        repo.upsert(DataSet.RAW_PRICE, symbol, [bar(d) for d in days])

    def evening(day: date) -> datetime:
        return datetime.combine(day, time(21, 10), KST)

    assert prepare_captured_training(settings, evening(days[-1]))["outcome"] == (
        "waiting-for-verified-universe"
    )
    store.save(snapshot(preliminary=False))
    assert prepare_captured_training(settings, evening(days[5]))["outcome"] == (
        "waiting-for-mature-labels"
    )
    result = prepare_captured_training(settings, evening(days[-1]))
    assert result["outcome"] == "training-published"
    path = result["bundle"]
    assert isinstance(path, Path)
    ResearchBundle.open(path).require_training()
    repeat = prepare_captured_training(settings, evening(days[-1]))
    assert repeat["outcome"] == "training-unchanged"
    assert repeat["bundle"] == str(path)
