from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from threading import Event
from uuid import UUID, uuid4

from trading_system.application.backtest_risk import execution_price
from trading_system.application.paper_automation import PaperAutomation, usable_quote
from trading_system.application.paper_broker import PaperBroker
from trading_system.data.repository import ParquetRepository
from trading_system.data.toss_paper import RegularSession, TossPaperFeed
from trading_system.data.types import KST, DataError, kr_symbol
from trading_system.domain.market import TradingStatus
from trading_system.domain.paper import PaperError, PaperPolicy, PaperQuote
from trading_system.domain.trading import OrderRequest, OrderStatus, Side


def checked_balance(broker: PaperBroker) -> dict[str, object]:
    fill_count, position_count = broker.reconcile()
    snapshot = broker.snapshot()
    return {
        "initial_cash": snapshot.initial_cash,
        "cash": snapshot.cash,
        "reserved_cash": snapshot.reserved_cash,
        "realized": snapshot.realized,
        "account": asdict(snapshot.account),
        "orders": [asdict(order) for order in snapshot.orders],
        "fills": [asdict(fill) for fill in snapshot.fills],
        "fill_count": fill_count,
        "position_count": position_count,
    }


def restore_paper_check(
    root: Path, policy: PaperPolicy, run_id: UUID, *, replay: bool
) -> dict[str, object]:
    mode = "replay" if replay else "wall-clock"
    db = root / "operations" / "paper" / run_id.hex / f"{mode}.sqlite3"
    if not db.is_file():
        raise PaperError("지정한 모의 검증 계좌를 찾을 수 없습니다.")
    return checked_balance(PaperBroker(db, policy))


def check_paper_quote(
    root: Path, policy: PaperPolicy, quote: PaperQuote, *, replay: bool
) -> dict[str, object]:
    run_id = uuid4()
    run = root / "operations" / "paper" / run_id.hex
    run.mkdir(parents=True)
    report: dict[str, object] = {
        "run_id": run_id.hex,
        "source": "Toss Open API",
        "quote": asdict(quote),
        "quote_max_age_seconds": policy.quote_max_age_seconds,
        "wall_clock": exercise(run / "wall-clock.sqlite3", policy, quote, replay=False),
    }
    if replay:
        report["replay"] = exercise(run / "replay.sqlite3", policy, quote, replay=True)
    return report


def exercise(
    path: Path, policy: PaperPolicy, quote: PaperQuote, *, replay: bool
) -> dict[str, object]:
    def quote_time() -> datetime:
        return quote.observed_at

    broker = PaperBroker(path, policy, clock=quote_time) if replay else PaperBroker(path, policy)
    checked_at = broker.now()
    age = (checked_at - quote.observed_at).total_seconds()
    if age < 0:
        return {"outcome": "future-quote", "checked_at": checked_at, "quote_age_seconds": age}
    broker.apply_quote(quote)
    session = quote.observed_at.astimezone(KST).date()
    buy = broker.submit(
        OrderRequest("check-buy", quote.symbol, Side.BUY, min(2, max(1, quote.ask_size)), session)
    )
    if buy.status is OrderStatus.FILLED:
        sell = broker.submit(OrderRequest("check-sell", quote.symbol, Side.SELL, 1, session))
        outcome = "round-trip" if sell.status is OrderStatus.FILLED else "sell-incomplete"
    else:
        order = broker.snapshot().orders[0]
        order_age = (order.created_at - quote.observed_at).total_seconds()
        stale = order_age > policy.quote_max_age_seconds
        outcome = "stale-rejected" if stale and not buy.filled_quantity else "buy-incomplete"
    before = checked_balance(broker)
    restored = checked_balance(PaperBroker(path, policy))
    if before != restored:
        raise PaperError("다시 연 모의 계좌의 잔고·주문·체결이 다릅니다.")
    if outcome == "stale-rejected" and (
        buy.status is not OrderStatus.REJECTED or restored["cash"] != policy.initial_cash
    ):
        raise PaperError("오래된 호가 주문이 체결되었거나 잔고가 바뀌었습니다.")
    return {
        "outcome": outcome,
        "checked_at": checked_at,
        "quote_age_seconds": age,
        "reconciled_after_reopen": True,
        "balance": restored,
    }


TEST_BUY = "opening-buy"
TEST_SELL = "opening-sell"


def advance_live_test(
    automation: PaperAutomation, quote: PaperQuote, window: RegularSession
) -> None:
    broker = automation.broker
    if not usable_quote(quote, broker.now(), window, automation.policy):
        return
    buy = broker.order(f"rule-{TEST_BUY}")
    if buy is None:
        rule_id, side, reference, required, size = TEST_BUY, Side.BUY, quote.ask, 2, quote.ask_size
    elif buy.status is OrderStatus.FILLED:
        bought = [
            fill for fill in broker.snapshot().fills if fill.order_id == buy.request.client_order_id
        ]
        if not bought or quote.observed_at <= max(fill.quote_at for fill in bought):
            return
        rule_id, side, reference, required, size = (
            TEST_SELL,
            Side.SELL,
            quote.bid,
            1,
            quote.bid_size,
        )
    else:
        automation.on_quote(quote, window)
        return
    if reference is None or size < required or quote.status is not TradingStatus.ACTIVE:
        return
    if not any(rule.id == rule_id for rule in automation.rules()):
        limit = int(execution_price(Decimal(reference), side, automation.policy.slippage_bps))
        automation.arm(quote.symbol, side, required, limit, rule_id=rule_id)
    automation.on_quote(quote, window)


def live_test_result(
    automation: PaperAutomation, folder: Path, code: str, session: date
) -> dict[str, object] | None:
    broker = automation.broker
    buy, sell = (broker.order(f"rule-{name}") for name in (TEST_BUY, TEST_SELL))
    if (
        buy is None
        or sell is None
        or any(order.status is not OrderStatus.FILLED for order in (buy, sell))
    ):
        return None
    snapshot = broker.snapshot()
    fills = sorted(snapshot.fills, key=lambda fill: (fill.filled_at, fill.side is Side.SELL))
    if (
        buy.request.symbol != code
        or sell.request.symbol != code
        or buy.filled_quantity != 2
        or sell.filled_quantity != 1
        or any(
            fill.filled_at.astimezone(KST).date() != session
            or not timedelta(0)
            <= fill.filled_at - fill.quote_at
            <= timedelta(seconds=automation.policy.quote_max_age_seconds)
            for fill in fills
        )
        or snapshot.free_shares != {code: 1}
        or not fills
        or not any(fill.side is Side.BUY for fill in fills)
        or not any(fill.side is Side.SELL for fill in fills)
        or max(fill.quote_at for fill in fills if fill.side is Side.BUY)
        >= min(fill.quote_at for fill in fills if fill.side is Side.SELL)
    ):
        raise PaperError("자동 모의투자 검증의 호가 시각·거래 수량·보유 잔고가 일치하지 않습니다.")
    expected_cash = snapshot.initial_cash + sum(
        (fill.price * fill.quantity if fill.side is Side.SELL else -fill.price * fill.quantity)
        - fill.fee
        - fill.tax
        for fill in fills
    )
    before = checked_balance(broker)
    restored = checked_balance(PaperBroker(folder / "state.sqlite3", automation.policy))
    if expected_cash != snapshot.cash or before != restored:
        raise PaperError("자동 모의투자 체결과 재개방한 계좌의 현금·보유 잔고가 일치하지 않습니다.")
    return {
        "outcome": "passed",
        "session": session,
        "source": "Toss Open API",
        "symbol": code,
        "buy_shares": 2,
        "sell_shares": 1,
        "positions_after": 1,
        "reconciled_after_reopen": True,
        "balance": restored,
    }


def run_live_paper_test(
    root: Path,
    policy: PaperPolicy,
    feed: TossPaperFeed,
    symbol: str,
    session: date,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, object]:
    code = kr_symbol(symbol)
    folder = root / "operations" / "paper-live" / session.isoformat() / code
    report: dict[str, object] = {"session": session, "symbol": code, "source": "Toss Open API"}
    today = clock().astimezone(KST).date()
    date_outcome = (
        "waiting-for-scheduled-session" if today < session else "scheduled-session-missed"
    )
    if today != session and not (folder / "state.sqlite3").is_file():
        return report | {"outcome": date_outcome}
    with ParquetRepository(folder / "scheduler").collection_lock():
        automation = PaperAutomation(folder, policy, clock=clock)
        completed = live_test_result(automation, folder, code, session)
        if completed is not None:
            return completed
        if clock().astimezone(KST).date() != session:
            return report | {"outcome": date_outcome}
        window = feed.regular_session(session)
        if window is None or not window.includes(clock()):
            return report | {"outcome": "outside-regular-session"}
        cutoff = min(window.end, clock() + timedelta(minutes=2))
        retry = Event()
        last_quote = None
        errors: list[str] = []
        while clock() < cutoff:
            try:
                snapshot = feed.quote(code)
                last_quote = snapshot.observed_at
                advance_live_test(automation, snapshot, window)
                completed = live_test_result(automation, folder, code, session)
                if completed is not None:
                    return completed
            except (DataError, OSError, ValueError) as error:
                if len(errors) < 10:
                    errors.append(str(error))
            retry.wait(min(3, max(0, (cutoff - clock()).total_seconds())))
        return report | {
            "outcome": "live-test-incomplete",
            "last_quote_at": last_quote,
            "errors": errors,
            "balance": checked_balance(automation.broker),
        }
