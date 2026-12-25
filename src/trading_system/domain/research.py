from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

from trading_system.domain.market import Market


class Regime(StrEnum):
    UP = "UP"
    SIDEWAYS = "SIDEWAYS"
    DOWN = "DOWN"


@dataclass(frozen=True, slots=True)
class RegimeEstimate:
    market: Market
    regime: Regime
    risk: float
    volatility: float
    up_probability: float | None = None
    down_probability: float | None = None


@dataclass(frozen=True, slots=True)
class FeatureRow:
    symbol: str
    session: date
    values: Mapping[str, float | None]


@dataclass(frozen=True, slots=True)
class ForwardLabel:
    symbol: str
    signal_session: date
    entry_session: date
    exit_session: date
    horizon: int
    absolute_return: float
    alpha_return: float | None = None
    rank_grade: int | None = None
    market: Market | None = None
    benchmark_return: float | None = None
    available_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class TimedValue:
    session: date
    available_at: datetime
    value: float


@dataclass(frozen=True, slots=True)
class Prediction:
    symbol: str
    session: date
    rank_score: float
    percentile: float
    expected_returns: Mapping[int, float]


@dataclass(frozen=True, slots=True)
class WalkForwardFold:
    train_sessions: tuple[date, ...]
    test_sessions: tuple[date, ...]


@dataclass(frozen=True, slots=True)
class BacktestSummary:
    sessions: tuple[date, ...]
    equity: tuple[float, ...]
    metrics: Mapping[str, float]
