from datetime import date, datetime, timedelta
from pathlib import Path

from trading_system.application.paper_automation import PaperAutomation
from trading_system.application.paper_checks import (
    advance_live_test,
    live_test_result,
    run_live_paper_test,
)
from trading_system.data.toss_paper import RegularSession, TossPaperFeed
from trading_system.data.types import KST
from trading_system.domain.paper import PaperPolicy, PaperQuote
from trading_system.domain.trading import OrderStatus, Side

DAY = date(2026, 12, 28)
START = datetime(2026, 12, 28, 9, 0, tzinfo=KST)
END = datetime(2026, 12, 28, 15, 20, tzinfo=KST)
WINDOW = RegularSession(START, END)
CODE = "005930"


def test_automatic_conditions_use_fresh_quotes_and_submit_once_after_reopen(tmp_path: Path) -> None:
    now = START + timedelta(minutes=4)
    policy = PaperPolicy(slippage_bps=0)
    paper = PaperAutomation(tmp_path, policy, clock=lambda: now)
    rule = paper.arm(CODE, Side.BUY, 2, 50_000)
    stale = PaperQuote(CODE, now - timedelta(seconds=61), 49_900, 50_000, 10, 10)
    assert paper.on_quote(stale, WINDOW) == []
    assert paper.broker.order(rule.order_id) is None

    valid = PaperQuote(CODE, now - timedelta(seconds=2), 49_900, 50_100, 10, 10)
    assert paper.on_quote(valid, WINDOW) == []
    assert paper.broker.order(rule.order_id) is None
    crossed = PaperQuote(CODE, now - timedelta(seconds=1), 49_900, 50_000, 10, 10)
    (buy,) = paper.on_quote(crossed, WINDOW)
    assert buy.status is OrderStatus.FILLED and buy.filled_quantity == 2
    assert buy.request.client_order_id == rule.order_id

    reopened = PaperAutomation(tmp_path, policy, clock=lambda: now)
    waiting = reopened.arm(CODE, Side.SELL, 1, 52_000)
    reopened.cancel(waiting)
    later = PaperQuote(CODE, now, 52_000, 52_100, 10, 10)
    assert reopened.on_quote(later, WINDOW) == []
    assert reopened.broker.order(waiting.order_id) is None
    assert reopened.broker.snapshot().free_shares == {CODE: 2}
    assert reopened.broker.reconcile() == (1, 1)


def test_scheduled_test_requires_two_real_time_quotes_and_reconciles(tmp_path: Path) -> None:
    now = START + timedelta(minutes=6)
    folder = tmp_path / "operations" / "paper-live" / DAY.isoformat() / CODE
    policy = PaperPolicy()
    paper = PaperAutomation(folder, policy, clock=lambda: now)
    quote = PaperQuote(CODE, now - timedelta(seconds=2), 49_900, 50_000, 10, 10)
    advance_live_test(paper, quote, WINDOW)
    assert paper.broker.snapshot().free_shares == {CODE: 2}
    advance_live_test(paper, quote, WINDOW)
    assert live_test_result(paper, folder, CODE, DAY) is None

    reopened = PaperAutomation(folder, policy, clock=lambda: now)
    newer = PaperQuote(CODE, now - timedelta(seconds=1), 50_000, 50_100, 10, 10)
    advance_live_test(reopened, newer, WINDOW)
    result = live_test_result(reopened, folder, CODE, DAY)
    assert result is not None
    assert result["outcome"] == "passed"
    assert result["reconciled_after_reopen"] is True
    assert reopened.broker.snapshot().free_shares == {CODE: 1}
    assert reopened.broker.reconcile() == (2, 1)
    assert not (tmp_path / "paper").exists()


def test_future_session_does_not_open_an_account_or_request_a_quote(tmp_path: Path) -> None:
    class NoNetworkFeed(TossPaperFeed):
        def __init__(self) -> None:
            pass

    result = run_live_paper_test(
        tmp_path,
        PaperPolicy(),
        NoNetworkFeed(),
        CODE,
        DAY,
        clock=lambda: START - timedelta(days=2),
    )
    assert result["outcome"] == "waiting-for-scheduled-session"
    assert not (tmp_path / "operations").exists()
