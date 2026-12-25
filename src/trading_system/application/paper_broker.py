import sqlite3
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from pathlib import Path

from trading_system.application.backtest_risk import cash_charge, execution_price, tick
from trading_system.data.types import KST, kr_symbol
from trading_system.domain.market import TradingStatus
from trading_system.domain.paper import (
    MAX_PRICE,
    MAX_QUANTITY,
    PaperError,
    PaperFill,
    PaperOrder,
    PaperPolicy,
    PaperQuote,
    PaperSnapshot,
)
from trading_system.domain.trading import (
    AccountSnapshot,
    OrderRecord,
    OrderRequest,
    OrderStatus,
    Position,
    Side,
)
from trading_system.infrastructure.paper_store import PaperStore

OPEN = (OrderStatus.SUBMITTED, OrderStatus.PARTIAL)


def read_request(row: sqlite3.Row) -> OrderRequest:
    return OrderRequest(
        row["client_order_id"],
        row["symbol"],
        Side(row["side"]),
        row["quantity"],
        date.fromisoformat(row["signal_session"]),
        Decimal(row["limit_price"]) if row["limit_price"] is not None else None,
    )


def read_order(row: sqlite3.Row) -> OrderRecord:
    return OrderRecord(
        read_request(row),
        OrderStatus(row["status"]),
        datetime.fromisoformat(row["updated_at"]),
        row["filled"],
        f"P-{row['client_order_id']}",
    )


def read_quote(row: sqlite3.Row) -> PaperQuote:
    return PaperQuote(
        row["symbol"],
        datetime.fromisoformat(row["observed_at"]),
        row["bid"],
        row["ask"],
        row["bid_size"],
        row["ask_size"],
        TradingStatus(row["trading_status"]),
    )


def read_fill(row: sqlite3.Row) -> PaperFill:
    return PaperFill(
        row["order_id"],
        row["symbol"],
        Side(row["side"]),
        datetime.fromisoformat(row["filled_at"]),
        datetime.fromisoformat(row["quote_at"]),
        row["quantity"],
        row["price"],
        row["fee"],
        row["tax"],
        row["realized"],
    )


def account_row(db: sqlite3.Connection) -> sqlite3.Row:
    row: sqlite3.Row = db.execute("SELECT * FROM paper_account WHERE id = 1").fetchone()
    return row


def row_by_id(db: sqlite3.Connection, order_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute(
        "SELECT * FROM paper_orders WHERE client_order_id = ?", (order_id,)
    ).fetchone()
    return row


def snapshot_orders(db: sqlite3.Connection, symbol: str) -> list[sqlite3.Row]:
    return list(
        db.execute(
            "SELECT * FROM paper_orders WHERE symbol = ? AND status IN (?, ?) ORDER BY sequence",
            (symbol, *OPEN),
        )
    )


def reserved_cash(db: sqlite3.Connection) -> int:
    result: int = db.execute(
        """SELECT COALESCE(SUM((quantity-filled)*reserve_per_share), 0)
           FROM paper_orders WHERE side = 'BUY' AND status IN (?, ?)""",
        OPEN,
    ).fetchone()[0]
    return result


def inventory(db: sqlite3.Connection, symbol: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute(
        "SELECT * FROM paper_positions WHERE symbol = ?", (symbol,)
    ).fetchone()
    return row


def sellable(db: sqlite3.Connection, symbol: str) -> int:
    position = inventory(db, symbol)
    if position is None:
        return 0
    reserved = db.execute(
        """SELECT COALESCE(SUM(quantity-filled), 0) FROM paper_orders
           WHERE symbol = ? AND side = 'SELL' AND status IN (?, ?)""",
        (symbol, *OPEN),
    ).fetchone()[0]
    return int(position["quantity"]) - int(reserved)


def basis_for_sale(basis: int, total: int, quantity: int) -> int:
    return int((Decimal(basis) * quantity / total).quantize(Decimal(1), rounding=ROUND_HALF_UP))


class PaperBroker:
    def __init__(
        self,
        path: Path,
        policy: PaperPolicy,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.store = PaperStore(path, policy.initial_cash)
        self.policy = policy
        self.clock = clock

    def now(self) -> datetime:
        value = self.clock()
        if value.utcoffset() is None:
            raise PaperError("모의 주문 시계에 시간대가 필요합니다.")
        return value.astimezone(UTC)

    def account(self) -> AccountSnapshot:
        with self.store.transaction(write=False) as db:
            return self._account(db)

    def _account(self, db: sqlite3.Connection) -> AccountSnapshot:
        row = account_row(db)
        equity = Decimal(row["cash"])
        positions = []
        for position in db.execute(
            """SELECT p.*, q.mark FROM paper_positions p
               LEFT JOIN paper_quotes q ON p.symbol = q.symbol ORDER BY p.symbol"""
        ):
            average = Decimal(position["basis"]) / position["quantity"]
            market_price = Decimal(position["mark"]) if position["mark"] is not None else average
            equity += market_price * position["quantity"]
            positions.append(
                Position(
                    position["symbol"],
                    position["quantity"],
                    average,
                    date.fromisoformat(position["opened_session"]),
                )
            )
        return AccountSnapshot(equity, Decimal(row["cash"] - reserved_cash(db)), tuple(positions))

    def snapshot(self) -> PaperSnapshot:
        with self.store.transaction(write=False) as db:
            row = account_row(db)
            account = self._account(db)
            quotes = {
                quote["symbol"]: read_quote(quote)
                for quote in db.execute("SELECT * FROM paper_quotes")
            }
            order_rows = db.execute(
                """SELECT * FROM paper_orders WHERE status IN (?, ?) OR sequence IN
                   (SELECT sequence FROM paper_orders ORDER BY sequence DESC LIMIT 100)
                   ORDER BY sequence DESC""",
                OPEN,
            )
            fill_rows = db.execute(
                """SELECT f.*, o.symbol, o.side FROM paper_fills f JOIN paper_orders o
                   ON f.order_id = o.client_order_id ORDER BY f.sequence DESC LIMIT 100"""
            )
            return PaperSnapshot(
                account,
                row["initial_cash"],
                row["cash"],
                reserved_cash(db),
                row["realized"],
                bool(row["halted"]),
                quotes,
                {position.symbol: sellable(db, position.symbol) for position in account.positions},
                tuple(
                    PaperOrder(
                        read_order(item),
                        datetime.fromisoformat(item["created_at"]),
                        item["message"],
                    )
                    for item in order_rows
                ),
                tuple(read_fill(item) for item in fill_rows),
            )

    def order(self, client_order_id: str) -> OrderRecord | None:
        with self.store.transaction(write=False) as db:
            row = row_by_id(db, client_order_id)
            return read_order(row) if row is not None else None

    def cancel(self, client_order_id: str) -> OrderRecord:
        with self.store.transaction() as db:
            row = row_by_id(db, client_order_id)
            if row is None:
                raise PaperError("해당 모의 주문을 찾을 수 없습니다.")
            if row["status"] in OPEN:
                self._status(
                    db,
                    client_order_id,
                    OrderStatus.CANCELED,
                    row["filled"],
                    self.now(),
                    "잔여 주문 취소",
                )
                row = self._required(db, client_order_id)
            return read_order(row)

    def set_halted(self, value: bool) -> None:
        with self.store.transaction() as db:
            db.execute("UPDATE paper_account SET halted = ? WHERE id = 1", (int(value),))

    def submit(self, request: OrderRequest) -> OrderRecord:
        request = replace(request, symbol=kr_symbol(request.symbol))
        if len(request.client_order_id) > 100 or request.quantity > MAX_QUANTITY:
            raise PaperError("주문 ID 또는 수량 한도를 확인하세요.")
        now = self.now()
        limit = request.limit_price
        if limit is not None and (limit > MAX_PRICE or limit % tick(limit) != 0):
            raise PaperError("지정가의 원 단위와 호가 단위를 확인하세요.")
        with self.store.transaction() as db:
            previous = row_by_id(db, request.client_order_id)
            if previous is not None:
                if read_request(previous) != request:
                    raise PaperError("같은 주문 ID에 다른 주문 내용이 있습니다.")
                return read_order(previous)
            book = self._quote(db, request.symbol)
            fee = self.policy.buy_fee_bps if request.side is Side.BUY else self.policy.sell_fee_bps
            reference = self._reference(book, request.side, now)
            ceiling = (
                int(limit)
                if limit is not None
                else int(
                    execution_price(Decimal(reference), request.side, self.policy.slippage_bps)
                )
                if reference
                else 0
            )
            reserve = 0
            if request.side is Side.BUY and ceiling:
                buffer = (Decimal(ceiling) * Decimal(str(fee)) / 10_000).to_integral_value(
                    rounding=ROUND_CEILING
                )
                reserve = ceiling + int(buffer)
            reason = self._reject(db, request, book, reference, reserve)
            status = OrderStatus.REJECTED if reason else OrderStatus.SUBMITTED
            db.execute(
                """INSERT INTO paper_orders
                   (client_order_id, symbol, side, quantity, signal_session, limit_price,
                    reserve_per_share, status, filled, created_at, updated_at, message,
                    fee_bps, tax_bps, slippage_bps)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?)""",
                (
                    request.client_order_id,
                    request.symbol,
                    request.side,
                    request.quantity,
                    request.signal_session.isoformat(),
                    int(limit) if limit is not None else None,
                    reserve,
                    status,
                    now.isoformat(),
                    now.isoformat(),
                    reason or "체결 대기",
                    fee,
                    self.policy.tax_bps,
                    self.policy.slippage_bps,
                ),
            )
            if not reason and book is not None:
                self._match(db, book, now)
            row = self._required(db, request.client_order_id)
            if limit is None and row["status"] in OPEN:
                self._status(
                    db,
                    request.client_order_id,
                    OrderStatus.CANCELED,
                    row["filled"],
                    now,
                    "시장가 즉시 체결 후 잔량 취소",
                )
                row = self._required(db, request.client_order_id)
            return read_order(row)

    def apply_quote(self, quote: PaperQuote) -> bool:
        symbol = kr_symbol(quote.symbol)
        now = self.now()
        observed = quote.observed_at.astimezone(UTC)
        if observed > now:
            raise PaperError("현재 시각 이후의 호가는 적용할 수 없습니다.")
        with self.store.transaction() as db:
            old = self._quote(db, symbol)
            if old is not None and observed <= old.observed_at:
                return False
            mark = quote.mark
            db.execute(
                """INSERT INTO paper_quotes VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(symbol) DO UPDATE SET observed_at = excluded.observed_at,
                   bid=excluded.bid, ask=excluded.ask, bid_size=excluded.bid_size,
                   ask_size=excluded.ask_size, trading_status=excluded.trading_status,
                   mark=COALESCE(excluded.mark, paper_quotes.mark)""",
                (
                    symbol,
                    observed.isoformat(),
                    quote.bid,
                    quote.ask,
                    quote.bid_size,
                    quote.ask_size,
                    quote.status,
                    str(mark) if mark is not None else None,
                ),
            )
            self._match(db, replace(quote, symbol=symbol, observed_at=observed), now)
            return True

    def _quote(self, db: sqlite3.Connection, symbol: str) -> PaperQuote | None:
        row = db.execute("SELECT * FROM paper_quotes WHERE symbol = ?", (symbol,)).fetchone()
        return read_quote(row) if row is not None else None

    def _reference(self, book: PaperQuote | None, side: Side, now: datetime) -> int | None:
        if (
            book is None
            or book.status is not TradingStatus.ACTIVE
            or not timedelta(0)
            <= now - book.observed_at
            <= timedelta(seconds=self.policy.quote_max_age_seconds)
        ):
            return None
        return book.ask if side is Side.BUY else book.bid

    def _reject(
        self,
        db: sqlite3.Connection,
        request: OrderRequest,
        book: PaperQuote | None,
        reference: int | None,
        reserve: int,
    ) -> str:
        if book is not None and book.status is not TradingStatus.ACTIVE:
            return "거래 가능 상태의 종목 호가가 필요합니다."
        if request.limit_price is None and reference is None:
            return "시장가 주문에는 유효한 최신 호가가 필요합니다."
        if request.side is Side.BUY:
            account = account_row(db)
            if account["halted"]:
                return "신규 매수 중지 상태입니다."
            if reserve * request.quantity > account["cash"] - reserved_cash(db):
                return "가용 현금이 부족합니다."
        elif request.quantity > sellable(db, request.symbol):
            return "매도 가능 수량이 부족합니다."
        return ""

    def _match(self, db: sqlite3.Connection, book: PaperQuote, now: datetime) -> None:
        sizes = {Side.BUY: book.ask_size, Side.SELL: book.bid_size}
        halted = bool(account_row(db)["halted"])
        for row in snapshot_orders(db, book.symbol):
            request = read_request(row)
            side = request.side
            reference = self._reference(book, side, now)
            if reference is None or not sizes[side] or (side is Side.BUY and halted):
                continue
            price = int(execution_price(Decimal(reference), side, row["slippage_bps"]))
            limit = request.limit_price
            if limit is not None and (
                (side is Side.BUY and price > limit) or (side is Side.SELL and price < limit)
            ):
                continue
            quantity = min(row["quantity"] - row["filled"], sizes[side])
            self._fill(db, row, book, price, quantity, now)
            sizes[side] -= quantity
        db.execute(
            "UPDATE paper_quotes SET bid_size=?, ask_size=? WHERE symbol=?",
            (sizes[Side.SELL], sizes[Side.BUY], book.symbol),
        )

    def _fill(
        self,
        db: sqlite3.Connection,
        row: sqlite3.Row,
        book: PaperQuote,
        price: int,
        quantity: int,
        now: datetime,
    ) -> None:
        request = read_request(row)
        notional = price * quantity
        fee = int(cash_charge(Decimal(notional), row["fee_bps"]))
        tax = 0
        realized = 0
        position = inventory(db, request.symbol)
        if request.side is Side.BUY:
            cost = notional + fee
            cash_delta = -cost
            if position is None:
                db.execute(
                    "INSERT INTO paper_positions VALUES (?, ?, ?, ?)",
                    (request.symbol, quantity, cost, now.astimezone(KST).date().isoformat()),
                )
            else:
                db.execute(
                    "UPDATE paper_positions SET quantity=quantity+?, basis=basis+? WHERE symbol=?",
                    (quantity, cost, request.symbol),
                )
        else:
            if position is None or quantity > position["quantity"]:
                raise PaperError("저장된 매도 가능 수량을 대조할 수 없습니다.")
            cost = basis_for_sale(position["basis"], position["quantity"], quantity)
            tax = int(cash_charge(Decimal(notional), row["tax_bps"]))
            cash_delta = notional - fee - tax
            realized = cash_delta - cost
            if quantity == position["quantity"]:
                db.execute("DELETE FROM paper_positions WHERE symbol=?", (request.symbol,))
            else:
                db.execute(
                    "UPDATE paper_positions SET quantity=quantity-?, basis=basis-? WHERE symbol=?",
                    (quantity, cost, request.symbol),
                )
        db.execute(
            "UPDATE paper_account SET cash=cash+?, realized=realized+? WHERE id=1",
            (cash_delta, realized),
        )
        db.execute(
            """INSERT INTO paper_fills
               (order_id, filled_at, quote_at, quantity, price, fee, tax, realized)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                request.client_order_id,
                now.isoformat(),
                book.observed_at.isoformat(),
                quantity,
                price,
                fee,
                tax,
                realized,
            ),
        )
        total = row["filled"] + quantity
        status = OrderStatus.FILLED if total == row["quantity"] else OrderStatus.PARTIAL
        self._status(
            db,
            request.client_order_id,
            status,
            total,
            now,
            "체결 완료" if status is OrderStatus.FILLED else "부분 체결",
        )

    def _status(
        self,
        db: sqlite3.Connection,
        client_id: str,
        status: OrderStatus,
        filled: int,
        now: datetime,
        message: str,
    ) -> None:
        db.execute(
            "UPDATE paper_orders SET status=?, filled=?, updated_at=?, message=? "
            "WHERE client_order_id=?",
            (status, filled, now.isoformat(), message, client_id),
        )

    def _required(self, db: sqlite3.Connection, order_id: str) -> sqlite3.Row:
        row = row_by_id(db, order_id)
        if row is None:
            raise PaperError("저장된 주문을 읽을 수 없습니다.")
        return row

    def reconcile(self) -> tuple[int, int]:
        with self.store.transaction(write=False) as db:
            account = account_row(db)
            cash, realized = account["initial_cash"], 0
            holdings: dict[str, tuple[int, int]] = {}
            fills = 0
            for row in db.execute(
                """SELECT f.*, o.side, o.symbol FROM paper_fills f JOIN paper_orders o
                   ON f.order_id=o.client_order_id ORDER BY f.sequence"""
            ):
                fill = read_fill(row)
                shares, basis = holdings.get(fill.symbol, (0, 0))
                notional = fill.price * fill.quantity
                if fill.side is Side.BUY:
                    cost = notional + fill.fee
                    cash -= cost
                    holdings[fill.symbol] = (shares + fill.quantity, basis + cost)
                else:
                    if shares < fill.quantity:
                        raise PaperError("체결 원장에서 매도 수량이 보유 수량을 초과합니다.")
                    proceeds = notional - fill.fee - fill.tax
                    removed = basis_for_sale(basis, shares, fill.quantity)
                    cash += proceeds
                    realized += proceeds - removed
                    if shares == fill.quantity:
                        del holdings[fill.symbol]
                    else:
                        holdings[fill.symbol] = (shares - fill.quantity, basis - removed)
                fills += 1
            actual = {
                row["symbol"]: (row["quantity"], row["basis"])
                for row in db.execute("SELECT * FROM paper_positions")
            }
            errors = db.execute(
                """SELECT o.client_order_id FROM paper_orders o
                   LEFT JOIN paper_fills f ON o.client_order_id=f.order_id
                   GROUP BY o.client_order_id HAVING COALESCE(SUM(f.quantity), 0) != o.filled"""
            ).fetchone()
            if (
                cash != account["cash"]
                or realized != account["realized"]
                or holdings != actual
                or errors
                or reserved_cash(db) > cash
                or any(sellable(db, symbol) < 0 for symbol in actual)
            ):
                raise PaperError("체결 원장과 현금·보유 잔고·주문 수량이 일치하지 않습니다.")
            return fills, len(actual)
