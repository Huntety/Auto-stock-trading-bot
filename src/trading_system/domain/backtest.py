from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum
from math import isfinite

from trading_system.domain.market import DailyBar, Market
from trading_system.domain.trading import OrderRequest, OrderStatus

ZERO = Decimal(0)
ONE = Decimal(1)
BPS = Decimal(10_000)


class Strategy(StrEnum):
    EQUAL = "동일 비중"
    MOMENTUM = "모멘텀"
    MODEL = "저장된 모델 예측"


class Allocation(StrEnum):
    EQUAL = "동일 비중"
    VOLATILITY = "변동성 역비중"


class MarketEvent(StrEnum):
    SUSPENDED = "SUSPENDED"
    DELISTED = "DELISTED"
    CORPORATE_ACTION = "CORPORATE_ACTION"


@dataclass(frozen=True, slots=True)
class BacktestPolicy:
    buy_fee_bps: float = 15
    sell_fee_bps: float = 15
    tax_bps: float = 20
    slippage_bps: float = 10
    participation_pct: float = 1
    settlement_days: int = 2
    holding_days: int = 5
    max_positions: int = 10
    max_symbol_pct: float = 10
    max_exposure_pct: float = 95
    cash_reserve_pct: float = 5
    max_sector_pct: float = 0
    stop_loss_pct: float = 8
    daily_loss_pct: float = 3
    max_drawdown_pct: float = 15
    min_edge_bps: float = 0
    emergency_stop: bool = False
    allocation: Allocation = Allocation.EQUAL

    def __post_init__(self) -> None:
        if any(
            type(value) is not int or value < 1 for value in (self.holding_days, self.max_positions)
        ):
            raise ValueError("보유 기간과 최대 종목 수는 양의 정수여야 합니다.")
        if type(self.settlement_days) is not int or not 0 <= self.settlement_days <= 5:
            raise ValueError("결제 대기일은 0~5 거래일이어야 합니다.")
        for value in (
            self.participation_pct,
            self.max_symbol_pct,
            self.max_exposure_pct,
            self.cash_reserve_pct,
            self.max_sector_pct,
            self.stop_loss_pct,
            self.daily_loss_pct,
            self.max_drawdown_pct,
        ):
            if not isfinite(value) or not 0 <= value <= 100:
                raise ValueError("리스크 비율은 0~100% 범위여야 합니다.")
        if not self.participation_pct or not self.max_symbol_pct or not self.max_exposure_pct:
            raise ValueError("참여율, 종목 비중 및 총노출 한도는 0보다 커야 합니다.")
        for value in (
            self.buy_fee_bps,
            self.sell_fee_bps,
            self.tax_bps,
            self.slippage_bps,
            self.min_edge_bps,
        ):
            if not isfinite(value) or not 0 <= value <= 1000:
                raise ValueError("거래비용과 요구 수익률은 0~1,000bp 범위여야 합니다.")
        if type(self.emergency_stop) is not bool or not isinstance(self.allocation, Allocation):
            raise ValueError("비상 중지와 배분 방식 설정을 확인하세요.")


@dataclass(frozen=True, slots=True)
class Signal:
    score: float
    expected_return: float | None


@dataclass(frozen=True, slots=True)
class MarketTape:
    sessions: tuple[date, ...]
    prices: Mapping[str, Mapping[date, DailyBar]]
    benchmarks: Mapping[Market, Mapping[date, Decimal]] = field(default_factory=dict)
    sectors: Mapping[date, Mapping[str, str]] = field(default_factory=dict)
    events: Mapping[tuple[date, str], MarketEvent] = field(default_factory=dict)
    tax_schedule: Mapping[Market, tuple[tuple[date, float], ...]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class BacktestRequest:
    start: date
    end: date
    capital: int
    strategy: Strategy
    policy: BacktestPolicy

    def __post_init__(self) -> None:
        if self.start >= self.end or type(self.capital) is not int or self.capital <= 0:
            raise ValueError("시작일은 종료일보다 빨라야 하며 초기 자본은 양의 정수여야 합니다.")


@dataclass(frozen=True, slots=True)
class PendingOrder:
    request: OrderRequest
    reason: str


@dataclass(frozen=True, slots=True)
class Execution:
    order: PendingOrder
    session: date
    status: OrderStatus
    reason: str
    filled: int = 0
    open_price: Decimal | None = None
    price: Decimal | None = None
    fee: Decimal = ZERO
    tax: Decimal = ZERO
    slippage: Decimal = ZERO
    pnl: Decimal | None = None
    holding_sessions: int | None = None


@dataclass(slots=True)
class Holding:
    shares: int
    basis: Decimal
    opened: int
    market: Market
    exit_reason: str | None = None


@dataclass(frozen=True, slots=True)
class EquityPoint:
    session: date
    equity: Decimal
    cash: Decimal
    receivable: Decimal
    exposure: Decimal
    drawdown: float
    stale_marks: int


@dataclass(frozen=True, slots=True)
class RiskEvent:
    session: date
    reason: str
    symbol: str | None = None


@dataclass(slots=True)
class BacktestResult:
    equity: list[EquityPoint]
    orders: list[Execution]
    risks: list[RiskEvent]
    holdings: dict[str, Holding]
    marks: dict[str, Decimal]
    metrics: dict[str, float | int | None]
    benchmarks: dict[Market, dict[date, float]]
