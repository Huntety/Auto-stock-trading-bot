from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum


class LiveError(RuntimeError):
    """An account read or guarded order operation could not proceed."""


class DispatchStatus(StrEnum):
    UNKNOWN = "UNKNOWN"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    REJECTED = "REJECTED"


@dataclass(frozen=True, slots=True)
class LiveAccount:
    sequence: int
    fingerprint: str
    label: str


@dataclass(frozen=True, slots=True)
class LiveHolding:
    symbol: str
    name: str
    quantity: Decimal
    average: Decimal
    last: Decimal


@dataclass(frozen=True, slots=True)
class LiveOrder:
    broker_id: str
    symbol: str
    side: str
    price: Decimal | None
    quantity: Decimal
    filled: Decimal
    status: str
    ordered_at: datetime


@dataclass(frozen=True, slots=True)
class LiveSnapshot:
    buying_power: Decimal
    holdings_value: Decimal
    holdings: tuple[LiveHolding, ...]
    open_orders: tuple[LiveOrder, ...]
    recent_orders: tuple[LiveOrder, ...]
    checked_at: datetime

    def orders_by_id(self) -> dict[str, LiveOrder]:
        # REST reads open orders first, then closed orders.
        return {item.broker_id: item for item in (*self.open_orders, *self.recent_orders)}


@dataclass(frozen=True, slots=True)
class LiveApproval:
    account_fingerprint: str
    session: date
    max_order: int
    max_day_buy: int
    max_loss: int
    opening_mark: int

    def __post_init__(self) -> None:
        for value in (self.max_order, self.max_day_buy, self.max_loss, self.opening_mark):
            if type(value) is not int or value <= 0:
                raise ValueError(
                    "실전 주문 한도 및 시작 자산에는 승인된 양의 원화 금액이 필요합니다."
                )


@dataclass(frozen=True, slots=True)
class Dispatch:
    key: str
    action: str
    status: DispatchStatus
    broker_id: str | None
    session: date
    message: str
    observed_status: str | None = None
    observed_filled: str | None = None
