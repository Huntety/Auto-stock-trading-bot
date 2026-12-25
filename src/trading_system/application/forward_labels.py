from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime

from trading_system.data.types import KST
from trading_system.domain.market import DailyBar, Market
from trading_system.domain.research import ForwardLabel


def generate_labels(
    stock_bars: Mapping[str, Mapping[date, DailyBar]],
    benchmark_bars: Mapping[Market, Mapping[date, DailyBar]],
    calendar: Sequence[date],
    signal_dates: Sequence[date],
    universe: Mapping[date, Mapping[str, Market]],
    *,
    horizons: Sequence[int],
    as_of: datetime,
    grades: int = 5,
) -> list[ForwardLabel]:
    if as_of.utcoffset() is None or grades < 2 or any(h <= 0 for h in horizons):
        raise ValueError("label as-of must carry a timezone and horizons and grades must be valid")
    sessions = sorted(set(calendar))
    session_index = {day: index for index, day in enumerate(sessions)}
    grouped: dict[tuple[date, int], list[ForwardLabel]] = defaultdict(list)
    for signal in sorted(set(signal_dates)):
        index = session_index.get(signal)
        if index is None:
            continue
        members = universe.get(signal, {})
        for horizon in sorted(set(horizons)):
            if index + 1 + horizon >= len(sessions):
                continue
            entry_day = sessions[index + 1]
            exit_day = sessions[index + 1 + horizon]
            if exit_day > as_of.astimezone(KST).date():
                continue
            for symbol, market in members.items():
                prices = stock_bars.get(symbol, {})
                entry, exit = prices.get(entry_day), prices.get(exit_day)
                if not entry or not exit or entry.volume <= 0 or exit.volume <= 0:
                    continue
                available_at = max(entry.available_at, exit.available_at)
                if available_at > as_of:
                    continue
                stock_return = float(exit.open / entry.open - 1)
                benchmark = benchmark_bars.get(market, {})
                first, last = benchmark.get(entry_day), benchmark.get(exit_day)
                benchmark_return = None
                if first and last and max(first.available_at, last.available_at) <= as_of:
                    benchmark_return = float(last.open / first.open - 1)
                    available_at = max(available_at, first.available_at, last.available_at)
                grouped[signal, horizon].append(
                    ForwardLabel(
                        symbol,
                        signal,
                        entry_day,
                        exit_day,
                        horizon,
                        stock_return,
                        alpha_return=stock_return - benchmark_return
                        if benchmark_return is not None
                        else None,
                        market=market,
                        benchmark_return=benchmark_return,
                        available_at=available_at,
                    )
                )

    result: list[ForwardLabel] = []
    for (session, _), labels in grouped.items():
        if (
            len(labels) != len(universe[session])
            or len(labels) < 2
            or any(label.alpha_return is None for label in labels)
        ):
            result.extend(labels)
        else:
            result.extend(rank_labels(labels, grades))
    return sorted(result, key=lambda label: (label.signal_session, label.horizon, label.symbol))


def rank_labels(labels: Sequence[ForwardLabel], grades: int) -> list[ForwardLabel]:
    ordered = sorted(labels, key=lambda row: row.alpha_return or 0.0)
    known = max(label.available_at for label in ordered if label.available_at is not None)
    result: list[ForwardLabel] = []
    index = 0
    while index < len(ordered):
        end = index + 1
        while end < len(ordered) and ordered[end].alpha_return == ordered[index].alpha_return:
            end += 1
        grade = (index + end - 1) * (grades - 1) // (2 * (len(ordered) - 1))
        result.extend(
            replace(label, rank_grade=grade, available_at=known) for label in ordered[index:end]
        )
        index = end
    return result
