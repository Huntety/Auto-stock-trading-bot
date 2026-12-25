from datetime import date, timedelta

import pytest

from trading_system.application.monthly_universe import MonthlyInputs, MonthlyUniverse
from trading_system.data.types import DataError
from trading_system.domain.market import Market, TradingStatus
from trading_system.domain.universe import (
    Listing,
    SecurityType,
    Turnover,
    UniversePolicy,
    UniverseReason,
)

MONTH = date(2026, 12, 1)
CUTOFF = date(2026, 11, 30)


def sessions(count: int) -> tuple[date, ...]:
    values: list[date] = []
    day = CUTOFF
    while len(values) < count:
        if day.weekday() < 5:
            values.append(day)
        day -= timedelta(days=1)
    return tuple(reversed(values))


def test_production_quotas_median_reason_codes_and_future_exclusion() -> None:
    dates = sessions(125)
    listings: list[Listing] = []
    rows: list[Turnover] = []
    for market, length in ((Market.KOSPI, 208), (Market.KOSDAQ, 108)):
        for index in range(length):
            code = f"{index + 1000:06d}"
            status = TradingStatus.ACTIVE
            if index == 0:
                status = TradingStatus.WATCHLIST
            elif index == 1:
                status = TradingStatus.SUSPENDED
            elif index == 2:
                status = TradingStatus.LIQUIDATION
            elif index == 3:
                status = TradingStatus.DELISTED
            security = SecurityType.SPAC if index == 4 else SecurityType.COMMON
            listed_at = dates[10] if index == 5 else date(2010, 1, 4)
            listings.append(Listing(market, code, f"Fixture {code}", listed_at, security, status))
            for day in dates[-20:]:
                if index == 6 and day == dates[-3]:
                    continue
                volume = 0 if index == 7 and day == CUTOFF else 10_000 - index
                rows.append(Turnover(market, code, day, volume))
    rows.extend(
        [
            Turnover(Market.KOSPI, "001207", MONTH, 999_999_999),
            Turnover(Market.KOSDAQ, "001107", MONTH, 999_999_999),
        ]
    )
    snapshot = MonthlyUniverse(UniversePolicy()).build(
        MONTH, MonthlyInputs(CUTOFF, (*dates, MONTH), listings, rows, "fixture")
    )

    assert not snapshot.preliminary
    assert snapshot.cutoff == CUTOFF
    assert snapshot.window_start == dates[-20]
    expected = {
        "001000": UniverseReason.WATCHLIST,
        "001001": UniverseReason.SUSPENDED,
        "001002": UniverseReason.LIQUIDATION,
        "001003": UniverseReason.DELISTED,
        "001004": UniverseReason.SECURITY,
        "001005": UniverseReason.RECENT_LISTING,
        "001006": UniverseReason.INCOMPLETE_WINDOW,
        "001007": UniverseReason.NO_TURNOVER,
    }
    for market, quota in ((Market.KOSPI, 200), (Market.KOSDAQ, 100)):
        selected = [row for row in snapshot.rows if row.market is market and row.included]
        assert len(selected) == quota
        assert selected[0].symbol == "001008"
        assert selected[-1].rank == quota
        assert {
            row.symbol: row.reason
            for row in snapshot.rows
            if row.market is market and row.symbol in expected
        } == expected


def test_median_ties_preliminary_and_cutoff() -> None:
    days = sessions(2)
    stocks = [
        Listing(Market.KOSPI, "000010", "Alpha", date(2020, 1, 1), SecurityType.COMMON),
        Listing(
            Market.KOSPI,
            "000020",
            "Beta",
            date(2020, 1, 1),
            SecurityType.COMMON,
            TradingStatus.ACTIVE,
        ),
        Listing(
            Market.KOSDAQ,
            "000030",
            "Gamma",
            date(2020, 1, 1),
            SecurityType.COMMON,
            TradingStatus.ACTIVE,
        ),
    ]
    rows = [
        Turnover(stock.market, stock.symbol, day, 9007199254740992 + index)
        for stock in stocks
        for index, day in enumerate(days)
    ]
    engine = MonthlyUniverse(UniversePolicy(1, 1, 2, 2))
    inputs = MonthlyInputs(CUTOFF, days, stocks, rows, "fixture")
    preview = engine.build(MONTH, inputs, allow_unverified=True)
    strict = engine.build(MONTH, inputs)

    assert preview.preliminary and strict.preliminary
    assert preview.rows[0].symbol == "000010"
    assert preview.rows[0].twice_median_won == 18014398509481985
    assert preview.rows[1].reason is UniverseReason.CUTOFF
    assert any(
        row.symbol == "000010" and row.reason is UniverseReason.STATUS_UNVERIFIED
        for row in strict.rows
    )


def test_incomplete_market_snapshot_stops_monthly_construction() -> None:
    with pytest.raises(DataError, match="공통 거래일"):
        MonthlyUniverse(UniversePolicy()).build(
            MONTH, MonthlyInputs(CUTOFF, sessions(119), [], [], "fixture")
        )


def test_actual_market_below_limit_is_reported_as_such() -> None:
    inputs = MonthlyInputs(
        CUTOFF,
        [CUTOFF],
        [
            Listing(
                market,
                "000010",
                "Fixture",
                date(2020, 1, 1),
                SecurityType.COMMON,
                TradingStatus.ACTIVE,
            )
            for market in Market
        ],
        [Turnover(market, "000010", CUTOFF, 10) for market in Market],
        "fixture",
    )
    snapshot = MonthlyUniverse(UniversePolicy(200, 100, 1, 1)).build(MONTH, inputs)
    assert sum(row.included for row in snapshot.rows) == 2
