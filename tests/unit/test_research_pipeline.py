from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import TypedDict

import pytest

from trading_system.application.feature_panel import FeatureData, make_features
from trading_system.application.forward_labels import generate_labels
from trading_system.data.types import KST
from trading_system.domain.market import DailyBar, Instrument, Market, TradingStatus
from trading_system.domain.research import TimedValue

SYMBOLS = {"000010": Market.KOSPI, "000020": Market.KOSDAQ}
DAYS = [date(2026, 12, day) for day in (17, 18, 21, 22, 23, 24, 28)]
AS_OF = datetime(2026, 12, 30, 10, tzinfo=UTC)


class FeatureArgs(TypedDict):
    as_of: datetime
    signal_time: time
    groups: tuple[str, ...]


def bar(
    symbol: str,
    market: Market,
    session: date,
    price: int,
    *,
    release_days: int = 0,
    volume: int = 50,
) -> DailyBar:
    stock = Instrument(symbol, market, symbol, TradingStatus.ACTIVE)
    value = Decimal(price)
    stamp = datetime.combine(session + timedelta(days=release_days), time(17, 0), KST)
    return DailyBar(stock, session, stamp, stamp, "fixture", value, value, value, value, volume)


def test_strict_features_hide_late_bars_and_ignore_future_observations() -> None:
    a, b, c, *_ = DAYS
    original = {
        a: bar("000010", Market.KOSPI, a, 100),
        b: bar("000010", Market.KOSPI, b, 120, release_days=2),
        c: bar("000010", Market.KOSPI, c, 150),
    }
    request: FeatureArgs = {
        "as_of": AS_OF,
        "signal_time": time(20, 0),
        "groups": ("price", "flow", "macro"),
    }
    targets = {day: {"000010": Market.KOSPI} for day in DAYS}
    flow = TimedValue(a, datetime.combine(a, time(21, 0), KST), 3)
    macro = [
        TimedValue(a - timedelta(days=1), datetime.combine(a, time(15), KST), 100),
        TimedValue(a, datetime.combine(a, time(16), KST), 110),
        TimedValue(a, datetime.combine(b, time(15), KST), 500),
    ]
    data = FeatureData(
        {"000010": original}, {}, {}, {"000010": {"foreigner": {a: flow}}}, {"usdkrw": macro}
    )
    strict = make_features(data, DAYS, [a, b], targets, **request)
    assert [row.session for row in strict] == [a]
    assert strict[0].values["foreigner_net_share_ratio"] is None
    assert strict[0].values["usdkrw_change_1obs"] == pytest.approx(0.1)

    modified = {**original, c: bar("000010", Market.KOSPI, c, 999)}
    assert (
        make_features(
            FeatureData({"000010": modified}, {}, {}, data.flows, data.macro),
            DAYS,
            [a, b],
            targets,
            **request,
        )
        == strict
    )
    preview = make_features(data, DAYS, [a, b], targets, preview=True, **request)
    assert preview[1].values["return_1d"] == pytest.approx(0.2)
    assert preview[0].values["foreigner_net_share_ratio"] == pytest.approx(0.06)


def test_label_calendar_market_alpha_and_common_rank_availability() -> None:
    stock = {
        "000010": {
            day: bar("000010", Market.KOSPI, day, price)
            for day, price in zip(DAYS, (100, 100, 108, 112, 120, 125, 130), strict=True)
        },
        "000020": {
            day: bar("000020", Market.KOSDAQ, day, price, release_days=1)
            for day, price in zip(DAYS, (100, 100, 111, 116, 118, 121, 124), strict=True)
        },
    }
    benchmarks = {
        Market.KOSPI: {
            day: bar("KOSPI", Market.KOSPI, day, 100 + idx * 2) for idx, day in enumerate(DAYS)
        },
        Market.KOSDAQ: {
            day: bar("KOSDAQ", Market.KOSDAQ, day, 100 + idx) for idx, day in enumerate(DAYS)
        },
    }
    family = generate_labels(
        stock, benchmarks, DAYS, [DAYS[0]], {DAYS[0]: SYMBOLS}, horizons=[3, 5, 10], as_of=AS_OF
    )
    first = [label for label in family if label.horizon == 3]
    assert len(family) == 4
    assert {label.entry_session for label in first} == {DAYS[1]}
    assert {label.exit_session for label in first} == {DAYS[4]}
    assert first[0].absolute_return == pytest.approx(0.20)
    assert first[0].alpha_return == pytest.approx(0.20 - (108 / 102 - 1))
    assert first[1].alpha_return == pytest.approx(0.18 - (104 / 101 - 1))
    assert [label.rank_grade for label in first] == [0, 4]
    assert first[0].available_at == first[1].available_at


def test_label_does_not_move_missing_entry_or_rank_an_incomplete_group() -> None:
    entry, exit = DAYS[1], DAYS[4]
    stock = {
        "000010": {
            entry: bar("000010", Market.KOSPI, entry, 100),
            exit: bar("000010", Market.KOSPI, exit, 105),
        },
        "000020": {
            DAYS[2]: bar("000020", Market.KOSDAQ, DAYS[2], 100),
            exit: bar("000020", Market.KOSDAQ, exit, 120),
        },
    }
    benchmark = {
        Market.KOSPI: {
            entry: bar("KOSPI", Market.KOSPI, entry, 101),
            exit: bar("KOSPI", Market.KOSPI, exit, 102),
        }
    }
    results = generate_labels(
        stock, benchmark, DAYS, [DAYS[0]], {DAYS[0]: SYMBOLS}, horizons=[3], as_of=AS_OF
    )
    assert [row.symbol for row in results] == ["000010"]
    assert results[0].alpha_return is not None and results[0].rank_grade is None
    assert not generate_labels(
        stock,
        benchmark,
        DAYS,
        [DAYS[0]],
        {DAYS[0]: SYMBOLS},
        horizons=[3],
        as_of=datetime.combine(exit, time(9), KST),
    )
