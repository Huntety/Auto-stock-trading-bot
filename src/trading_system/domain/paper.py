from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from math import isfinite

from trading_system.domain.market import TradingStatus
from trading_system.domain.trading import AccountSnapshot, OrderRecord, Side

MAX_QUANTITY = 1_000_000
MAX_PRICE = 1_000_000_000


class PaperError(RuntimeError):
    """A simulated order, quote, or account operation failed."""


@dataclass(frozen=True, slots=True)
class PaperPolicy:
    initial_cash: int = 10_000_000
    buy_fee_bps: float = 15.0
    sell_fee_bps: float = 15.0
    tax_bps: float = 20.0
    slippage_bps: float = 10.0
    quote_max_age_seconds: int = 60

    def __post_init__(self) -> None:
        if type(self.initial_cash) is not int or not 1 <= self.initial_cash <= 10**13:
            raise ValueError("초기 가상 현금은 1원~10조원 범위여야 합니다.")
        if (
            type(self.quote_max_age_seconds) is not int
            or not 1 <= self.quote_max_age_seconds <= 600
        ):
            raise ValueError("호가 유효 시간은 1~600초 범위여야 합니다.")
        for value in (self.buy_fee_bps, self.sell_fee_bps, self.tax_bps, self.slippage_bps):
            if not isfinite(value) or not 0 <= value <= 1000:
                raise ValueError("모의 거래비용은 0~1,000bp 범위여야 합니다.")


@dataclass(frozen=True, slots=True)
class PaperQuote:
    symbol: str
    observed_at: datetime
    bid: int | None
    ask: int | None
    bid_size: int
    ask_size: int
    status: TradingStatus = TradingStatus.ACTIVE

    def __post_init__(self) -> None:
        if self.observed_at.utcoffset() is None:
            raise ValueError("호가 시각에 시간대가 필요합니다.")
        for price, size in ((self.bid, self.bid_size), (self.ask, self.ask_size)):
            if price is not None and (type(price) is not int or not 0 < price <= MAX_PRICE):
                raise ValueError("호가 가격은 원 단위 양의 정수여야 합니다.")
            if type(size) is not int or not 0 <= size < 2**63 or (price is None and size):
                raise ValueError("호가 잔량을 확인하세요.")
        if self.bid is not None and self.ask is not None and self.bid > self.ask:
            raise ValueError("매수 호가가 매도 호가보다 높습니다.")

    @property
    def mark(self) -> Decimal | None:
        if self.bid is not None and self.ask is not None:
            return (Decimal(self.bid) + self.ask) / 2
        side = self.bid if self.bid is not None else self.ask
        return Decimal(side) if side is not None else None


@dataclass(frozen=True, slots=True)
class PaperOrder:
    record: OrderRecord
    created_at: datetime
    message: str


@dataclass(frozen=True, slots=True)
class PaperFill:
    order_id: str
    symbol: str
    side: Side
    filled_at: datetime
    quote_at: datetime
    quantity: int
    price: int
    fee: int
    tax: int
    realized: int


@dataclass(frozen=True, slots=True)
class PaperSnapshot:
    account: AccountSnapshot
    initial_cash: int
    cash: int
    reserved_cash: int
    realized: int
    halted: bool
    quotes: dict[str, PaperQuote]
    free_shares: dict[str, int]
    orders: tuple[PaperOrder, ...]
    fills: tuple[PaperFill, ...]
