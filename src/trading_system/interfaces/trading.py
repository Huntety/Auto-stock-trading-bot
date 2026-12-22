from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Protocol

from trading_system.domain.market import Instrument
from trading_system.domain.research import BacktestSummary, Prediction, RegimeEstimate
from trading_system.domain.trading import AccountSnapshot, Decision, OrderRecord, OrderRequest


class ITradingStrategy(Protocol):
    def decide(
        self,
        regimes: Sequence[RegimeEstimate],
        predictions: Sequence[Prediction],
        account: AccountSnapshot,
        open_orders: Sequence[OrderRecord],
    ) -> Sequence[Decision]: ...


class IPortfolioAllocator(Protocol):
    def allocate(
        self, decisions: Sequence[Decision], account: AccountSnapshot, prices: Mapping[str, Decimal]
    ) -> Sequence[OrderRequest]: ...


class IRiskManager(Protocol):
    def rejection_reason(
        self,
        request: OrderRequest,
        instrument: Instrument,
        account: AccountSnapshot,
        open_orders: Sequence[OrderRecord],
    ) -> str | None: ...


class IBroker(Protocol):
    def account(self) -> AccountSnapshot: ...

    def submit(self, request: OrderRequest) -> OrderRecord: ...

    def order(self, client_order_id: str) -> OrderRecord | None: ...

    def cancel(self, client_order_id: str) -> OrderRecord: ...


class IExecutionEngine(Protocol):
    def execute(self, orders: Sequence[OrderRequest]) -> Sequence[OrderRecord]: ...


class IBacktestEngine(Protocol):
    def run(self, start: date, end: date) -> BacktestSummary: ...
