import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from trading_system.application.paper_broker import PaperBroker
from trading_system.domain.paper import PaperError, PaperPolicy, PaperQuote
from trading_system.domain.trading import OrderRequest, OrderStatus, RunMode, Side
from trading_system.infrastructure.settings import Settings, StrategySettings
from trading_system.infrastructure.state import StateError, initialize_state

STAMP = datetime(2026, 7, 20, 1, tzinfo=UTC)
CODE = "005930"
COSTS = PaperPolicy(100_000, 100, 100, 200, 100)
ZERO = PaperPolicy(100_000, 0, 0, 0, 0)


def order(key: str, side: Side, quantity: int, limit: int | None = None) -> OrderRequest:
    return OrderRequest(
        key, CODE, side, quantity, STAMP.date(), Decimal(limit) if limit is not None else None
    )


def quote(now: datetime, price: int, shares: int) -> PaperQuote:
    return PaperQuote(CODE, now, price, price, shares, shares)


def test_buy_sell_balance_fees_and_recovery(tmp_path: Path) -> None:
    path = tmp_path / "paper.sqlite3"
    broker = PaperBroker(path, COSTS, clock=lambda: STAMP)
    assert broker.apply_quote(quote(STAMP, 1000, 20))
    assert broker.submit(order("buy", Side.BUY, 3)).status is OrderStatus.FILLED
    (buy,) = broker.snapshot().fills
    assert (buy.price, buy.quantity, buy.fee) == (1010, 3, 30)
    assert broker.snapshot().cash == 96_940

    later = STAMP + timedelta(seconds=1)
    reopened = PaperBroker(path, replace(COSTS, initial_cash=999), clock=lambda: later)
    assert reopened.apply_quote(quote(later, 1200, 20))
    sell_request = order("sell", Side.SELL, 2)
    sold = reopened.submit(sell_request)
    assert sold.status is OrderStatus.FILLED
    assert reopened.submit(sell_request) == sold
    with pytest.raises(PaperError, match="같은 주문 ID"):
        reopened.submit(order("sell", Side.SELL, 1))
    final = PaperBroker(path, COSTS, clock=lambda: later)
    snapshot = final.snapshot()
    assert (snapshot.initial_cash, snapshot.cash, snapshot.realized) == (100_000, 99_244, 264)
    assert snapshot.account.equity == Decimal(100_444)
    (position,) = snapshot.account.positions
    assert position.quantity == 1 and position.average_cost == Decimal(1020)
    assert final.reconcile() == (2, 1)
    sale = snapshot.fills[0]
    assert (sale.price, sale.fee, sale.tax, sale.realized) == (1188, 24, 48, 264)


def test_pending_partial_restart_duplicate_quote_and_cancel(tmp_path: Path) -> None:
    clock = [STAMP]
    path = tmp_path / "paper.sqlite3"
    broker = PaperBroker(path, ZERO, clock=lambda: clock[0])
    broker.apply_quote(quote(STAMP, 1010, 10))
    assert broker.submit(order("limit", Side.BUY, 5, 1000)).status is OrderStatus.SUBMITTED
    assert broker.snapshot().reserved_cash == 5_000
    clock[0] += timedelta(seconds=1)
    partial = quote(clock[0], 995, 2)
    assert broker.apply_quote(partial)
    restored = PaperBroker(path, ZERO, clock=lambda: clock[0])
    assert not restored.apply_quote(partial)
    assert not restored.apply_quote(quote(STAMP, 990, 300))
    matched = restored.order("limit")
    assert matched and matched.status is OrderStatus.PARTIAL and matched.filled_quantity == 2
    snapshot = restored.snapshot()
    assert snapshot.cash == 98_010 and snapshot.reserved_cash == 3_000
    assert snapshot.account.available_cash == Decimal(95_010)
    clock[0] += timedelta(seconds=1)
    restored.apply_quote(quote(clock[0], 990, 1))
    canceled = restored.cancel("limit")
    assert restored.cancel("limit") == canceled
    assert canceled.status is OrderStatus.CANCELED and canceled.filled_quantity == 3
    assert restored.snapshot().reserved_cash == 0
    assert restored.reconcile() == (2, 1)


def test_market_remainders_reservations_stale_quotes_and_pause(tmp_path: Path) -> None:
    times = [STAMP]
    broker = PaperBroker(tmp_path / "paper.sqlite3", ZERO, clock=lambda: times[0])
    broker.apply_quote(quote(STAMP, 1000, 2))
    result = broker.submit(order("ioc", Side.BUY, 5))
    assert result.status is OrderStatus.CANCELED and result.filled_quantity == 2
    assert broker.snapshot().reserved_cash == 0
    assert broker.submit(order("oversell", Side.SELL, 3)).status is OrderStatus.REJECTED
    assert broker.submit(order("exit", Side.SELL, 2, 1300)).status is OrderStatus.SUBMITTED
    assert broker.snapshot().free_shares[CODE] == 0
    assert broker.submit(order("second-exit", Side.SELL, 1)).status is OrderStatus.REJECTED
    broker.cancel("exit")
    times[0] += timedelta(seconds=61)
    assert broker.submit(order("old", Side.BUY, 1)).status is OrderStatus.REJECTED
    assert (
        broker.submit(order("too-expensive", Side.BUY, 1, 100_000)).status is OrderStatus.REJECTED
    )
    broker.set_halted(True)
    broker.apply_quote(quote(times[0], 1000, 20))
    assert broker.submit(order("halt", Side.BUY, 1, 1000)).status is OrderStatus.REJECTED
    assert broker.submit(order("reduced", Side.SELL, 1)).status is OrderStatus.FILLED


def test_concurrent_retries_have_one_execution(tmp_path: Path) -> None:
    path = tmp_path / "paper.sqlite3"
    broker = PaperBroker(path, ZERO, clock=lambda: STAMP)
    broker.apply_quote(quote(STAMP, 1000, 10))
    request = order("retry", Side.BUY, 3)
    peers = [PaperBroker(path, ZERO, clock=lambda: STAMP) for _ in range(8)]
    with ThreadPoolExecutor(8) as pool:
        records = list(pool.map(lambda peer: peer.submit(request), peers))
    assert all(record == records[0] for record in records)
    assert broker.snapshot().cash == 97_000
    assert broker.reconcile() == (1, 1)


def test_process_exit_rolls_back_incomplete_fill_and_resumes(tmp_path: Path) -> None:
    path = tmp_path / "paper.sqlite3"
    broker = PaperBroker(path, ZERO, clock=lambda: STAMP)
    broker.submit(order("waiting", Side.BUY, 2, 1000))
    script = """
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from trading_system.application.paper_broker import PaperBroker
from trading_system.domain.paper import PaperPolicy, PaperQuote
class CrashBroker(PaperBroker):
    def _fill(self, *args):
        super()._fill(*args)
        os._exit(73)
when = datetime(2026, 7, 20, 1, 0, 1, tzinfo=UTC)
broker = CrashBroker(Path(sys.argv[1]), PaperPolicy(100_000, 0, 0, 0, 0), clock=lambda: when)
broker.apply_quote(PaperQuote("005930", when, 990, 990, 10, 10))
"""
    crash = subprocess.run([sys.executable, "-c", script, str(path)], check=False, timeout=20)
    assert crash.returncode == 73
    when = STAMP + timedelta(seconds=1)
    restored = PaperBroker(path, ZERO, clock=lambda: when)
    before = restored.snapshot()
    assert before.cash == 100_000 and before.reserved_cash == 2000
    assert not before.fills and not before.quotes
    assert restored.apply_quote(quote(when, 990, 10))
    assert restored.snapshot().cash == 98_020
    assert restored.reconcile() == (1, 1)


def test_legacy_paper_state_and_mode_guard(tmp_path: Path) -> None:
    strategy = StrategySettings((3, 5, 10), 3, 10)
    paper = Settings(RunMode.PAPER, tmp_path, strategy)
    backtest = replace(paper, mode=RunMode.BACKTEST)
    initialize_state(paper)
    initialize_state(backtest)
    broker = PaperBroker(paper.state_path, ZERO, clock=lambda: STAMP)
    initialize_state(paper)
    assert broker.snapshot().cash == 100_000
    with pytest.raises(StateError, match="does not belong"):
        PaperBroker(backtest.state_path, ZERO)
    with closing(sqlite3.connect(backtest.state_path)) as db:
        assert not db.execute("SELECT name FROM sqlite_master WHERE name LIKE 'paper_%'").fetchall()
