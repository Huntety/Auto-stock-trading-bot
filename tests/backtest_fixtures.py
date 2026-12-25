from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

from model_fixtures import DAYS, seed_benchmarks

from trading_system.data.repository import ParquetRepository
from trading_system.data.types import KST, DataRow, DataSet
from trading_system.domain.market import DailyBar, Instrument, Market, TradingStatus

CODE = "005930"
INSTRUMENT = Instrument(CODE, Market.KOSPI, "테스트 종목", TradingStatus.ACTIVE)


def bar(day: date, opened: int, *, close: int | None = None, volume: int = 100_000) -> DailyBar:
    start = Decimal(opened)
    end = start if close is None else Decimal(close)
    stamp = datetime.combine(day, time(16), KST)
    return DailyBar(
        INSTRUMENT,
        day,
        stamp,
        stamp,
        "fixture",
        start,
        max(start, end),
        min(start, end),
        end,
        volume,
    )


def seed_backtest(root: Path) -> None:
    seed_benchmarks(root)
    repo = ParquetRepository(root / "toss")
    prices: list[DataRow] = []
    for index, day in enumerate(DAYS):
        entry = bar(day, 1000 + index, close=1001 + index)
        prices.append(
            {
                "key": day.isoformat(),
                "session": day,
                "source": "fixture",
                "available_at": entry.available_at,
                "collected_at": entry.collected_at,
                "open": entry.open,
                "high": entry.high,
                "low": entry.low,
                "close": entry.close,
                "volume": entry.volume,
            }
        )
    repo.upsert(DataSet.RAW_PRICE, CODE, prices)
    first = prices[0]
    repo.upsert(
        DataSet.DETAILS,
        CODE,
        [
            {
                "key": CODE,
                "session": first["session"],
                "source": "fixture",
                "available_at": first["available_at"],
                "collected_at": first["collected_at"],
                "name": INSTRUMENT.name,
                "market": Market.KOSPI,
                "status": TradingStatus.ACTIVE,
                "security_type": "EQUITY",
                "common_share": True,
                "listed_from": date(1980, 1, 1),
                "shares_outstanding": 100_000,
            }
        ],
    )
