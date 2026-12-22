from collections.abc import Sequence
from datetime import date, datetime
from typing import Protocol

from trading_system.domain.market import DailyBar, Instrument


class IDataProvider(Protocol):
    def instruments(self, *, as_of: datetime) -> Sequence[Instrument]: ...

    def daily_bars(
        self, symbols: Sequence[str], start: date, end: date, *, as_of: datetime
    ) -> Sequence[DailyBar]: ...


class IDataRepository(Protocol):
    def upsert_bars(self, bars: Sequence[DailyBar]) -> None: ...

    def daily_bars(
        self, symbols: Sequence[str], start: date, end: date, *, as_of: datetime
    ) -> Sequence[DailyBar]: ...


class IUniverseSelector(Protocol):
    def select(
        self, instruments: Sequence[Instrument], bars: Sequence[DailyBar], *, as_of: datetime
    ) -> Sequence[Instrument]: ...
