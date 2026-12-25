from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from statistics import fmean, pstdev

from trading_system.application.features import (
    BUILTIN_GROUPS,
    INVESTORS,
    FeatureContext,
    FeatureGroup,
    Features,
    change,
)
from trading_system.data.types import KST
from trading_system.domain.market import DailyBar, Market
from trading_system.domain.research import FeatureRow, TimedValue

type PriceSeries = Mapping[str, Mapping[date, DailyBar]]
type NumberSeries = Mapping[str, Mapping[date, TimedValue]]
type Benchmarks = Mapping[Market, Mapping[date, DailyBar]]


@dataclass(frozen=True, slots=True)
class FeatureData:
    prices: PriceSeries
    benchmarks: Benchmarks
    turnover: NumberSeries
    flows: Mapping[str, NumberSeries]
    macro: Mapping[str, Sequence[TimedValue]]


def safe_bar(series: Mapping[date, DailyBar], day: date, cutoff: datetime) -> DailyBar | None:
    bar = series.get(day)
    return bar if bar is not None and bar.available_at <= cutoff else None


def amount(series: Mapping[date, TimedValue], day: date, cutoff: datetime) -> float | None:
    value = series.get(day)
    return value.value if value is not None and value.available_at <= cutoff else None


def context(
    data: FeatureData, symbol: str, days: Sequence[date], cutoff: datetime, signal_as_of: datetime
) -> FeatureContext:
    bars = data.prices.get(symbol, {})
    flows = data.flows.get(symbol, {})
    return FeatureContext(
        history=tuple(safe_bar(bars, day, cutoff) for day in days),
        turnover=tuple(amount(data.turnover.get(symbol, {}), day, cutoff) for day in days),
        flows={
            investor: tuple(amount(flows.get(investor, {}), day, cutoff) for day in days)
            for investor in INVESTORS
        },
        macro=data.macro,
        session=days[-1],
        as_of=signal_as_of,
    )


def cross_features(
    contexts: Mapping[str, FeatureContext],
    peers: Mapping[str, Market],
    benchmarks: Benchmarks,
    days: Sequence[date],
    cutoff: datetime,
    sectors: Mapping[str, str],
) -> dict[str, Features]:
    momentum = {
        code: change([float(bar.close) if bar else None for bar in ctx.history], 5)
        for code, ctx in contexts.items()
    }
    market_momentum: dict[Market, float | None] = {}
    for market in Market:
        closes = [safe_bar(benchmarks.get(market, {}), day, cutoff) for day in days[-6:]]
        market_momentum[market] = change([float(bar.close) if bar else None for bar in closes], 5)

    industry: dict[str, list[float | None]] = {}
    for code in peers:
        if code in sectors:
            industry.setdefault(sectors[code], []).append(momentum.get(code))

    out: dict[str, Features] = {}
    for code in contexts:
        stock_return = momentum.get(code)
        peer_market = peers.get(code)
        benchmark = market_momentum.get(peer_market) if peer_market is not None else None
        members = industry.get(sectors.get(code, ""), [])
        industry_average = (
            fmean([item for item in members if item is not None])
            if (len(members) >= 2 and None not in members)
            else None
        )
        out[code] = {
            "market_excess_return_5d": stock_return - benchmark
            if stock_return is not None and benchmark is not None
            else None,
            "industry_excess_return_5d": stock_return - industry_average
            if stock_return is not None and industry_average is not None
            else None,
        }

    measures = {
        "return_5d": momentum,
        "turnover": {code: ctx.turnover[-1] for code, ctx in contexts.items()},
        "foreign_flow": {code: ctx.flows["foreigner"][-1] for code, ctx in contexts.items()},
    }
    for name, measure in measures.items():
        sample = {code: value for code in peers if (value := measure.get(code)) is not None}
        complete = len(sample) == len(peers) and len(sample) >= 2
        average = fmean(sample.values()) if complete else 0.0
        deviation = pstdev(sample.values()) if complete else 0.0
        ordered = sorted(sample.values()) if complete else []
        for code, row in out.items():
            value = sample.get(code)
            key = f"cross_{name}"
            row[f"{key}_rank"] = row[f"{key}_percentile"] = row[f"{key}_z"] = None
            if complete and value is not None:
                lower = sum(item < value for item in ordered)
                equal = ordered.count(value)
                row[f"{key}_rank"] = float(len(ordered) - lower - equal + 1)
                row[f"{key}_percentile"] = (lower + (equal - 1) / 2) / (len(ordered) - 1)
                row[f"{key}_z"] = (value - average) / deviation if deviation else 0.0
    return out


def make_features(
    data: FeatureData,
    calendar: Sequence[date],
    signal_dates: Sequence[date],
    targets: Mapping[date, Mapping[str, Market]],
    *,
    as_of: datetime,
    signal_time: time,
    groups: Sequence[str],
    preview: bool = False,
    sectors: Mapping[date, Mapping[str, str]] | None = None,
    registry: Mapping[str, FeatureGroup] = BUILTIN_GROUPS,
) -> list[FeatureRow]:
    if as_of.utcoffset() is None or signal_time.utcoffset() is not None:
        raise ValueError(
            "as-of needs a timezone and the configured signal time must be KST wall clock"
        )
    unknown = set(groups) - (set(registry) | {"cross_section"})
    if unknown:
        raise ValueError(f"unknown feature groups: {', '.join(sorted(unknown))}")
    sessions = sorted(set(calendar))
    positions = {day: index for index, day in enumerate(sessions)}
    rows: list[FeatureRow] = []
    for day in sorted(set(signal_dates)):
        index = positions.get(day)
        wall_clock = datetime.combine(day, signal_time, KST)
        if index is None or wall_clock > as_of:
            continue
        history = sessions[max(index - 79, 0) : index + 1]
        cutoff = as_of if preview else wall_clock
        cohort = targets.get(day, {})
        contexts = {code: context(data, code, history, cutoff, wall_clock) for code in cohort}
        cross = (
            cross_features(
                contexts, cohort, data.benchmarks, history, cutoff, (sectors or {}).get(day, {})
            )
            if "cross_section" in groups
            else {}
        )
        for code, ctx in contexts.items():
            if ctx.history[-1] is None:
                continue
            values: Features = {}
            for key in groups:
                if key != "cross_section":
                    values.update(registry[key](ctx))
            values.update(cross.get(code, {}))
            rows.append(FeatureRow(code, day, values))
    return rows
