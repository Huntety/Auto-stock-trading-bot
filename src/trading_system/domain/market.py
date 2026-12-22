from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum


class Market(StrEnum):
    KOSPI = "KOSPI"
    KOSDAQ = "KOSDAQ"


class TradingStatus(StrEnum):
    ACTIVE = "ACTIVE"
    WATCHLIST = "WATCHLIST"
    SUSPENDED = "SUSPENDED"
    LIQUIDATION = "LIQUIDATION"
    DELISTED = "DELISTED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class Instrument:
    symbol: str
    market: Market
    name: str
    status: TradingStatus
    industry: str | None = None


@dataclass(frozen=True, slots=True)
class DailyBar:
    instrument: Instrument
    session: date
    available_at: datetime
    collected_at: datetime
    source: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    turnover: Decimal | None = None
    adjustment_factor: Decimal | None = None

    def __post_init__(self) -> None:
        for timestamp in (self.available_at, self.collected_at):
            if timestamp.utcoffset() is None:
                raise ValueError("bar timestamps must carry a timezone")
        if self.collected_at < self.available_at:
            raise ValueError("collection cannot precede availability")
        prices = (self.open, self.high, self.low, self.close)
        if any(not price.is_finite() or price <= 0 for price in prices):
            raise ValueError("OHLC must contain finite, positive prices")
        if self.low > min(self.open, self.close) or self.high < max(self.open, self.close):
            raise ValueError("OHLC range does not contain the open and close")
        if self.volume < 0:
            raise ValueError("volume cannot be negative")
        if self.turnover is not None and (not self.turnover.is_finite() or self.turnover < 0):
            raise ValueError("turnover must be finite and nonnegative")
        factor = self.adjustment_factor
        if factor is not None and (not factor.is_finite() or factor <= 0):
            raise ValueError("adjustment factor must be finite and positive")
