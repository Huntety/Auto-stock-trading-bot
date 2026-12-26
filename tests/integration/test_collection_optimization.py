from collections.abc import Iterator, Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from trading_system.application.collection import Collector, check_capture_span
from trading_system.data.repository import ParquetRepository
from trading_system.data.types import KST, DataCanceled, DataError, DataRow, DataSet, DateSpan

WHEN = datetime(2026, 7, 20, 20, 31, tzinfo=KST)
CODE = "005930"


def candle(stamp: datetime, close: int = 1000) -> DataRow:
    return {
        "key": "2026-07-20",
        "session": WHEN.date(),
        "source": "fixture",
        "available_at": stamp,
        "collected_at": stamp,
        "open": Decimal(1000),
        "high": Decimal(max(1000, close)),
        "low": Decimal(min(1000, close)),
        "close": Decimal(close),
        "volume": 50,
    }


def test_first_observation_is_kept_until_candle_values_change(tmp_path: Path) -> None:
    repository = ParquetRepository(tmp_path)
    dataset = DataSet.RAW_PRICE
    repository.upsert(dataset, CODE, [candle(WHEN)])
    (path,) = tmp_path.rglob("*.parquet")
    first_write = path.stat().st_mtime_ns
    later = WHEN + timedelta(days=1)
    repository.upsert(dataset, CODE, [candle(later)])
    assert path.stat().st_mtime_ns == first_write
    (first,) = repository.preview(dataset, CODE)
    assert first["collected_at"] == WHEN
    repository.upsert(dataset, CODE, [candle(later, 1100)])
    (revised,) = repository.preview(dataset, CODE)
    assert revised["collected_at"] == later and revised["close"] == Decimal(1100)


def test_buffered_pages_flush_once_and_preserve_accepted_rows_on_stop(tmp_path: Path) -> None:
    class CountingRepo(ParquetRepository):
        writes = 0

        def upsert(self, dataset: DataSet, key: str, rows: Sequence[DataRow]) -> None:
            self.writes += 1
            super().upsert(dataset, key, rows)

    repository = CountingRepo(tmp_path)
    collector = Collector(repository)

    def stopped() -> Iterator[list[DataRow]]:
        yield [candle(WHEN)]
        yield [candle(WHEN, 1100)]
        raise DataCanceled("fixture stop")

    with pytest.raises(DataCanceled):
        collector._write_pages(DataSet.RAW_PRICE, CODE, stopped())
    assert repository.writes == 1
    assert repository.preview(DataSet.RAW_PRICE, CODE)[0]["close"] == Decimal(1100)


def test_today_capture_is_explicit_after_close_and_for_one_date() -> None:
    today = DateSpan(WHEN.date(), WHEN.date())
    check_capture_span(today, WHEN, True)
    with pytest.raises(DataError, match="어제"):
        check_capture_span(today, WHEN, False)
    with pytest.raises(DataError, match="20:30"):
        check_capture_span(today, WHEN - timedelta(minutes=3), True)
    with pytest.raises(DataError, match="오늘 하루"):
        check_capture_span(DateSpan(WHEN.date() - timedelta(days=1), WHEN.date()), WHEN, True)
