from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from math import log, sqrt
from statistics import fmean, pstdev

from trading_system.domain.market import DailyBar
from trading_system.domain.research import TimedValue

type Features = dict[str, float | None]
type FeatureGroup = Callable[[FeatureContext], Features]
INVESTORS = ("foreigner", "institution", "individual")
MACRO_SERIES = (
    "usdkrw",
    "kr_rate",
    "us_rate",
    "kr10",
    "us10",
    "sp500",
    "nasdaq",
    "vix",
    "dxy",
    "wti",
)
RATE_SERIES = {"kr_rate", "us_rate", "kr10", "us10"}


@dataclass(frozen=True, slots=True)
class FeatureContext:
    history: tuple[DailyBar | None, ...]
    turnover: tuple[float | None, ...]
    flows: Mapping[str, tuple[float | None, ...]]
    macro: Mapping[str, Sequence[TimedValue]]
    session: date
    as_of: datetime


def tail[T](values: Sequence[T | None], count: int) -> list[T] | None:
    recent = values[-count:]
    if len(recent) != count or any(value is None for value in recent):
        return None
    return [value for value in recent if value is not None]


def ratio(first: float | None, second: float | None) -> float | None:
    if first is None or second is None or second == 0:
        return None
    return first / second


def change(values: Sequence[float | None], periods: int) -> float | None:
    if len(values) <= periods:
        return None
    result = ratio(values[-1], values[-periods - 1])
    return None if result is None else result - 1


def price_returns(ctx: FeatureContext) -> list[float | None]:
    return [float(bar.close) if bar is not None else None for bar in ctx.history]


def ema(values: Sequence[float], span: int) -> list[float]:
    decay = 2 / (span + 1)
    out = [values[0]]
    for value in values[1:]:
        out.append(decay * value + (1 - decay) * out[-1])
    return out


def price_trend(ctx: FeatureContext) -> Features:
    close = price_returns(ctx)
    out = {f"return_{period}d": change(close, period) for period in (1, 3, 5, 10, 20, 60)}
    for period in (5, 20, 60):
        values = tail(close, period)
        old = tail(close[:-5], period)
        average = fmean(values) if values else None
        distance = ratio(close[-1], average)
        slope = ratio(average, fmean(old) if old else None)
        out[f"sma_distance_{period}d"] = distance - 1 if distance is not None else None
        out[f"sma_slope_{period}d"] = slope - 1 if slope is not None else None
    recent = tail(close, 15)
    out["rsi_14d"] = None
    if recent:
        deltas = [right - left for left, right in zip(recent[:-1], recent[1:], strict=True)]
        gains = sum(max(delta, 0.0) for delta in deltas)
        losses = sum(max(-delta, 0.0) for delta in deltas)
        out["rsi_14d"] = 100 * gains / (gains + losses) if gains + losses else 50.0

    out["macd"], out["macd_signal"], out["macd_histogram"] = None, None, None
    warm = tail(close, 60)
    if warm:
        fast, slow = ema(warm, 12), ema(warm, 26)
        oscillator = [a - b for a, b in zip(fast, slow, strict=True)]
        signal = ema(oscillator, 9)[-1]
        out.update(macd=oscillator[-1], macd_signal=signal, macd_histogram=oscillator[-1] - signal)

    out["roc_10d"] = out["return_10d"]
    bars = tail(ctx.history, 20)
    highest = max(float(bar.high) for bar in bars) if bars else None
    lowest = min(float(bar.low) for bar in bars) if bars else None
    for label, level in (("high", highest), ("low", lowest)):
        value = ratio(close[-1], level)
        out[f"relative_to_{label}_20d"] = None if value is None else value - 1
    return out


def volatility(ctx: FeatureContext) -> Features:
    out: Features = dict.fromkeys(
        (
            "atr_14d",
            "volatility_20d",
            "bollinger_width_20d",
            "intraday_range",
            "overnight_gap",
            "max_drawdown_20d",
        )
    )
    recent = tail(ctx.history, 15)
    if recent:
        ranges = [
            max(
                float(bar.high - bar.low),
                abs(float(bar.high - prev.close)),
                abs(float(bar.low - prev.close)),
            )
            for prev, bar in zip(recent[:-1], recent[1:], strict=True)
        ]
        out["atr_14d"] = fmean(ranges)
    close = price_returns(ctx)
    long = tail(close, 21)
    if long:
        log_returns = [log(b / a) for a, b in zip(long[:-1], long[1:], strict=True)]
        out["volatility_20d"] = pstdev(log_returns) * sqrt(252)
    short = tail(close, 20)
    if short:
        out["bollinger_width_20d"] = 4 * pstdev(short) / fmean(short)
        high = short[0]
        max_drawdown = 0.0
        for value in short:
            high = max(high, value)
            max_drawdown = min(max_drawdown, value / high - 1)
        out["max_drawdown_20d"] = max_drawdown

    latest = ctx.history[-1]
    previous = ctx.history[-2] if len(ctx.history) >= 2 else None
    if latest:
        out["intraday_range"] = float((latest.high - latest.low) / latest.open)
        if previous:
            out["overnight_gap"] = float(latest.open / previous.close - 1)
    return out


def rolling_z(values: Sequence[float | None], count: int) -> float | None:
    sample = tail(values, count)
    if sample:
        sd = pstdev(sample)
        if sd > 0:
            return (sample[-1] - fmean(sample)) / sd
    return None


def liquidity(ctx: FeatureContext) -> Features:
    volume = [float(bar.volume) if bar is not None else None for bar in ctx.history]
    base = tail(volume[:-1], 20)
    out: Features = {
        "volume_change_1d": change(volume, 1),
        "turnover_change_1d": change(ctx.turnover, 1),
        "relative_volume_20d": ratio(volume[-1], fmean(base) if base else None),
        "volume_z_20d": rolling_z(volume, 20),
        "turnover_z_20d": rolling_z(ctx.turnover, 20),
        "obv_60d": None,
        "amihud_20d_mean": None,
    }
    recent = tail(ctx.history, 61)
    if recent:
        out["obv_60d"] = float(
            sum(
                bar.volume * ((bar.close > prev.close) - (bar.close < prev.close))
                for prev, bar in zip(recent[:-1], recent[1:], strict=True)
            )
        )
    closes = tail(price_returns(ctx), 21)
    turnovers = tail(ctx.turnover, 20)
    if closes and turnovers and all(turnovers):
        out["amihud_20d_mean"] = fmean(
            abs(last / first - 1) / turnover
            for first, last, turnover in zip(closes[:-1], closes[1:], turnovers, strict=True)
        )
    return out


def investor_flow(ctx: FeatureContext) -> Features:
    result: Features = {}
    latest = ctx.history[-1]
    for category in INVESTORS:
        values = ctx.flows.get(category) or (None,)
        recent = values[-1]
        denominator = float(latest.volume) if latest is not None else None
        result[f"{category}_net_share_ratio"] = ratio(recent, denominator)
        for days in (1, 3, 5, 10, 20):
            previous = tail(values, days)
            result[f"{category}_net_shares_{days}d"] = sum(previous) if previous else None
        last = tail(values, 5)
        previous = tail(values[:-5], 5)
        result[f"{category}_acceleration_5d_shares"] = (
            fmean(last) - fmean(previous) if last and previous else None
        )
        streak = 0
        if recent is not None and recent != 0:
            direction = 1 if recent > 0 else -1
            for item in reversed(values):
                if item is None or item * direction <= 0:
                    break
                streak += direction
        result[f"{category}_streak_sessions"] = float(streak) if recent is not None else None
    return result


def macro_signals(ctx: FeatureContext) -> Features:
    result: Features = {}
    for series in MACRO_SERIES:
        by_date: dict[date, TimedValue] = {}
        for snapshot in ctx.macro.get(series, ()):
            if snapshot.session > ctx.session or snapshot.available_at > ctx.as_of:
                continue
            previous = by_date.get(snapshot.session)
            if previous is None or previous.available_at < snapshot.available_at:
                by_date[snapshot.session] = snapshot
        dates = sorted(by_date)
        value = None
        if len(dates) >= 2:
            current = by_date[dates[-1]].value
            prior = by_date[dates[-2]].value
            value = current - prior if series in RATE_SERIES else change([prior, current], 1)
        result[f"{series}_change_1obs"] = value
    return result


BUILTIN_GROUPS: Mapping[str, FeatureGroup] = {
    "price": price_trend,
    "volatility": volatility,
    "liquidity": liquidity,
    "flow": investor_flow,
    "macro": macro_signals,
}
