from datetime import date, datetime, time, timedelta
from decimal import Decimal
from math import sin
from pathlib import Path

from trading_system.application.market_models import SIGNAL_TIME
from trading_system.data.model_store import ResearchBundle
from trading_system.data.repository import ParquetRepository
from trading_system.data.research_output import save_research
from trading_system.data.types import KST, DataRow, DataSet
from trading_system.data.universe_files import UniverseStore
from trading_system.domain.market import Market
from trading_system.domain.research import FeatureRow, ForwardLabel
from trading_system.domain.universe import (
    UniversePolicy,
    UniverseReason,
    UniverseRow,
    UniverseSnapshot,
)

HORIZONS = (3, 5, 10)
SYMBOLS = ("000001", "000002", "000003", "000004", "000005")
MARKETS = dict(zip(SYMBOLS, (Market.KOSPI,) * 3 + (Market.KOSDAQ,) * 2, strict=True))
DAYS = [
    date(2025, 1, 2) + timedelta(days=index)
    for index in range(200)
    if (date(2025, 1, 2) + timedelta(days=index)).weekday() < 5
]
PREDICT_DAY = DAYS[-1]
AS_OF = datetime.combine(PREDICT_DAY, time(20), KST)


def seed_stocks(root: Path, *, training: bool = True) -> tuple[ResearchBundle, ResearchBundle]:
    stop = 80
    source = [
        FeatureRow(
            symbol, day, {"return_5d": (slot - 2) * 0.025, "daily_range": 0.03 + position * 0.0001}
        )
        for position, day in enumerate(DAYS[:stop])
        for slot, symbol in enumerate(SYMBOLS)
    ]
    labels = [
        ForwardLabel(
            symbol,
            day,
            DAYS[position + 1],
            DAYS[position + 1 + horizon],
            horizon,
            (slot - 2) * horizon * 0.006 + 0.001,
            alpha_return=(slot - 2) * horizon * 0.006,
            rank_grade=slot,
            market=MARKETS[symbol],
            benchmark_return=0.001,
            available_at=datetime.combine(DAYS[position + 1 + horizon], time(16), KST),
        )
        for position, day in enumerate(DAYS[:stop])
        for horizon in HORIZONS
        for slot, symbol in enumerate(SYMBOLS)
    ]
    shared = {"as_of": AS_OF, "signal_time_kst": SIGNAL_TIME, "price_basis": DataSet.RAW_PRICE}
    fit = save_research(
        root / "research",
        source,
        labels,
        {
            **shared,
            "start": DAYS[0],
            "end": DAYS[stop - 1],
            "training": training,
            "verified_universe": training,
            "price_preview": not training,
        },
        training=training,
    )

    prediction = save_research(
        root / "research",
        [
            FeatureRow(symbol, PREDICT_DAY, {"return_5d": (slot - 2) * 0.025, "daily_range": 0.05})
            for slot, symbol in enumerate(SYMBOLS)
        ],
        [],
        {
            **shared,
            "start": PREDICT_DAY,
            "end": PREDICT_DAY,
            "training": False,
            "verified_universe": True,
            "price_preview": False,
        },
        training=False,
    )
    month = PREDICT_DAY.replace(day=1)
    UniverseStore(root / "universe").save(
        UniverseSnapshot(
            month,
            month - timedelta(days=1),
            month - timedelta(days=30),
            "fixture",
            False,
            UniversePolicy(),
            tuple(
                UniverseRow(MARKETS[symbol], symbol, symbol, UniverseReason.SELECTED)
                for symbol in SYMBOLS
            ),
        )
    )
    return ResearchBundle.open(fit), ResearchBundle.open(prediction)


def seed_benchmarks(root: Path) -> None:
    repo = ParquetRepository(root / "toss")
    for market in Market:
        rows: list[DataRow] = []
        for index, day in enumerate(DAYS):
            price = Decimal(f"{1000 + 70 * sin(index / 5) + index * 0.4:.5f}")
            stamp = datetime.combine(day, time(16), KST)
            rows.append(
                {
                    "key": day.isoformat(),
                    "session": day,
                    "source": "fixture",
                    "available_at": stamp,
                    "collected_at": stamp,
                    "open": price,
                    "high": price,
                    "low": price,
                    "close": price,
                    "volume": 100_000,
                }
            )
        repo.upsert(DataSet.BENCHMARK, market.value, rows)
