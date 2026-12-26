import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from threading import Event
from uuid import uuid4

from trading_system.application.backtest_risk import execution_price, tick
from trading_system.application.paper_broker import OPEN, PaperBroker
from trading_system.data.repository import ParquetRepository
from trading_system.data.toss_paper import RegularSession, TossPaperFeed
from trading_system.data.types import KST, DataError, kr_symbol
from trading_system.data.universe_files import atomic_json
from trading_system.domain.market import TradingStatus
from trading_system.domain.paper import MAX_PRICE, MAX_QUANTITY, PaperError, PaperPolicy, PaperQuote
from trading_system.domain.trading import OrderRecord, OrderRequest, Side


def automation_path(root: Path) -> Path:
    return root / "paper" / "automatic"


@dataclass(frozen=True, slots=True)
class PaperRule:
    id: str
    symbol: str
    side: Side
    quantity: int
    price: int
    canceled: bool = False

    @property
    def order_id(self) -> str:
        return f"rule-{self.id}"


def usable_quote(
    quote: PaperQuote, now: datetime, window: RegularSession, policy: PaperPolicy
) -> bool:
    return (
        window.includes(now)
        and window.includes(quote.observed_at)
        and timedelta(0)
        <= now - quote.observed_at
        <= timedelta(seconds=policy.quote_max_age_seconds)
    )


def reached_price(rule: PaperRule, quote: PaperQuote, policy: PaperPolicy) -> bool:
    reference, quantity = (
        (quote.ask, quote.ask_size) if rule.side is Side.BUY else (quote.bid, quote.bid_size)
    )
    if quote.status is not TradingStatus.ACTIVE or reference is None or not quantity:
        return False
    adjusted = execution_price(Decimal(reference), rule.side, policy.slippage_bps)
    return adjusted <= rule.price if rule.side is Side.BUY else adjusted >= rule.price


def decode_rule(row: sqlite3.Row) -> PaperRule:
    return PaperRule(
        row["id"],
        row["symbol"],
        Side(row["side"]),
        row["quantity"],
        row["price"],
        bool(row["canceled"]),
    )


class PaperAutomation:
    def __init__(
        self,
        folder: Path,
        policy: PaperPolicy,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.broker = PaperBroker(folder / "state.sqlite3", policy, clock=clock)
        self.policy = policy
        self.path = folder / "rules.sqlite3"
        with self.transaction(write=True) as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS conditions (
                    id TEXT PRIMARY KEY, symbol TEXT NOT NULL, side TEXT NOT NULL,
                    quantity INTEGER NOT NULL, price INTEGER NOT NULL, canceled INTEGER NOT NULL)"""
            )

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    def arm(
        self, symbol: str, side: Side, quantity: int, price: int, *, rule_id: str | None = None
    ) -> PaperRule:
        code = kr_symbol(symbol)
        if type(quantity) is not int or not 1 <= quantity <= MAX_QUANTITY:
            raise PaperError("자동 모의 주문 수량을 확인하세요.")
        if type(price) is not int or not 1 <= price <= MAX_PRICE or price % tick(Decimal(price)):
            raise PaperError("자동 모의 지정가와 호가 단위를 확인하세요.")
        rule = PaperRule(rule_id or uuid4().hex, code, side, quantity, price)
        with self.transaction(write=True) as db:
            found = db.execute("SELECT * FROM conditions WHERE id = ?", (rule.id,)).fetchone()
            if found is not None:
                if decode_rule(found) != rule:
                    raise PaperError("같은 자동 조건 ID에 다른 설정이 있습니다.")
                return rule
            db.execute(
                "INSERT INTO conditions VALUES (?, ?, ?, ?, ?, 0)",
                (rule.id, code, side.value, quantity, price),
            )
        return rule

    def rules(self) -> list[PaperRule]:
        with self.transaction() as db:
            return [
                decode_rule(row) for row in db.execute("SELECT * FROM conditions ORDER BY rowid")
            ]

    def cancel(self, rule: PaperRule) -> None:
        with self.transaction(write=True) as db:
            found = db.execute("SELECT * FROM conditions WHERE id = ?", (rule.id,)).fetchone()
            if found is None:
                raise PaperError("자동 조건을 찾을 수 없습니다.")
            if found["canceled"]:
                return
            order = self.broker.order(rule.order_id)
            if order is not None and order.status not in OPEN:
                raise PaperError("이미 종료된 가상 주문입니다.")
            if order is not None:
                self.broker.cancel(rule.order_id)
            db.execute("UPDATE conditions SET canceled = 1 WHERE id = ?", (rule.id,))

    def watched_symbols(self) -> tuple[str, ...]:
        snapshot = self.broker.snapshot()
        seen = {item.record.request.client_order_id: item.record for item in snapshot.orders}
        return tuple(
            sorted(
                {
                    rule.symbol
                    for rule in self.rules()
                    if not rule.canceled and rule.order_id not in seen
                }
                | {order.request.symbol for order in seen.values() if order.status in OPEN}
                | {position.symbol for position in snapshot.account.positions}
            )
        )

    def on_quote(self, quote: PaperQuote, window: RegularSession) -> list[OrderRecord]:
        if not usable_quote(quote, self.broker.now(), window, self.policy):
            return []
        if not self.broker.apply_quote(quote):
            return []
        orders = []
        with self.transaction(write=True) as db:
            rows = db.execute(
                "SELECT * FROM conditions WHERE symbol = ? AND canceled = 0 ORDER BY rowid",
                (quote.symbol,),
            ).fetchall()
            for row in rows:
                rule = decode_rule(row)
                now = self.broker.now()
                if not usable_quote(quote, now, window, self.policy):
                    break
                if self.broker.order(rule.order_id) is not None or not reached_price(
                    rule, quote, self.policy
                ):
                    continue
                request = OrderRequest(
                    rule.order_id,
                    rule.symbol,
                    rule.side,
                    rule.quantity,
                    now.astimezone(KST).date(),
                    Decimal(rule.price),
                )
                orders.append(self.broker.submit(request))
        return orders


def run_paper_automation(
    root: Path, policy: PaperPolicy, feed: TossPaperFeed, report_path: Path, stop: Event
) -> dict[str, object]:
    folder = automation_path(root)
    with ParquetRepository(folder / "scheduler").collection_lock():
        automation = PaperAutomation(folder, policy)
        broker = automation.broker
        day = broker.now().astimezone(KST).date()
        window = feed.regular_session(day)
        if window is None:
            return {"outcome": "market-closed", "session": day}
        if broker.now() < window.start:
            stop.wait((window.start - broker.now()).total_seconds())
        orders = 0
        while not stop.is_set() and window.includes(broker.now()):
            watch = automation.watched_symbols()
            errors: list[str] = []
            for code in watch:
                if not window.includes(broker.now()) or stop.is_set():
                    break
                try:
                    orders += len(automation.on_quote(feed.quote(code), window))
                except (DataError, PaperError, OSError, ValueError) as error:
                    if len(errors) < 20:
                        errors.append(f"{code} · {error}")
            balance = broker.snapshot()
            atomic_json(
                report_path,
                {
                    "outcome": "monitoring" if watch else "waiting-for-conditions",
                    "session": day,
                    "checked_at": broker.now(),
                    "watched": list(watch),
                    "orders_this_run": orders,
                    "fills": len(balance.fills),
                    "cash": balance.cash,
                    "errors": errors,
                },
            )
            stop.wait(5 if watch else 30)
        fills, positions = broker.reconcile()
        return {
            "outcome": "monitoring-stopped" if stop.is_set() else "session-ended",
            "session": day,
            "checked_at": broker.now(),
            "orders_this_run": orders,
            "fills": fills,
            "positions": positions,
            "cash": broker.snapshot().cash,
        }
