from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

from trading_system.application.paper_broker import PaperBroker
from trading_system.data.types import KST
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
