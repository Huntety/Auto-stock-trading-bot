from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum


class RunMode(StrEnum):
    BACKTEST = "BACKTEST"
    PAPER = "PAPER"
    LIVE = "LIVE"


class Side(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class Action(StrEnum):
    BUY = "BUY"
    SELL = "SELL"
    HOLD = "HOLD"


class OrderStatus(StrEnum):
    PENDING = "PENDING"
    SUBMITTED = "SUBMITTED"
    PARTIAL = "PARTIAL"
    FILLED = "FILLED"
    CANCELED = "CANCELED"
    REJECTED = "REJECTED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class OrderRequest:
    client_order_id: str
    symbol: str
    side: Side
    quantity: int
    signal_session: date
    limit_price: Decimal | None = None

    def __post_init__(self) -> None:
        if not self.client_order_id.strip() or not self.symbol.strip():
            raise ValueError("client order ID and symbol are required")
        if type(self.quantity) is not int or self.quantity <= 0:
            raise ValueError("order quantity must be a positive integer")
        limit = self.limit_price
        if limit is not None and (not limit.is_finite() or limit <= 0):
            raise ValueError("limit price must be finite and positive")


@dataclass(frozen=True, slots=True)
class OrderRecord:
    request: OrderRequest
    status: OrderStatus
    updated_at: datetime
    filled_quantity: int
    broker_order_id: str | None = None


@dataclass(frozen=True, slots=True)
class Position:
    symbol: str
    quantity: int
    average_cost: Decimal
    opened_session: date


@dataclass(frozen=True, slots=True)
class AccountSnapshot:
    equity: Decimal
    available_cash: Decimal
    positions: tuple[Position, ...]


@dataclass(frozen=True, slots=True)
class Decision:
    symbol: str
    action: Action
    reason: str
    quantity: int = 0
