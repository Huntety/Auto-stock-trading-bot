import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from trading_system.domain.paper import PaperError
from trading_system.domain.trading import RunMode
from trading_system.infrastructure.state import ensure_run_metadata

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS paper_account (
        id INTEGER PRIMARY KEY CHECK (id = 1), schema_version INTEGER NOT NULL,
        initial_cash INTEGER NOT NULL, cash INTEGER NOT NULL CHECK (cash >= 0),
        realized INTEGER NOT NULL, halted INTEGER NOT NULL CHECK (halted IN (0, 1)))""",
    """CREATE TABLE IF NOT EXISTS paper_positions (
        symbol TEXT PRIMARY KEY, quantity INTEGER NOT NULL CHECK (quantity > 0),
        basis INTEGER NOT NULL CHECK (basis > 0), opened_session TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS paper_quotes (
        symbol TEXT PRIMARY KEY, observed_at TEXT NOT NULL, bid INTEGER, ask INTEGER,
        bid_size INTEGER NOT NULL CHECK (bid_size >= 0),
        ask_size INTEGER NOT NULL CHECK (ask_size >= 0), trading_status TEXT NOT NULL,
        mark TEXT)""",
    """CREATE TABLE IF NOT EXISTS paper_orders (
        sequence INTEGER PRIMARY KEY, client_order_id TEXT UNIQUE NOT NULL,
        symbol TEXT NOT NULL, side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
        quantity INTEGER NOT NULL CHECK (quantity > 0), signal_session TEXT NOT NULL,
        limit_price INTEGER, reserve_per_share INTEGER NOT NULL,
        status TEXT NOT NULL, filled INTEGER NOT NULL CHECK (filled BETWEEN 0 AND quantity),
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, message TEXT NOT NULL,
        fee_bps REAL NOT NULL, tax_bps REAL NOT NULL, slippage_bps REAL NOT NULL)""",
    """CREATE INDEX IF NOT EXISTS paper_orders_open_by_symbol
        ON paper_orders(symbol, status, sequence)""",
    """CREATE TABLE IF NOT EXISTS paper_fills (
        sequence INTEGER PRIMARY KEY,
        order_id TEXT NOT NULL REFERENCES paper_orders(client_order_id),
        filled_at TEXT NOT NULL, quote_at TEXT NOT NULL,
        quantity INTEGER NOT NULL CHECK (quantity > 0),
        price INTEGER NOT NULL CHECK (price > 0), fee INTEGER NOT NULL CHECK (fee >= 0),
        tax INTEGER NOT NULL CHECK (tax >= 0), realized INTEGER NOT NULL)""",
    """CREATE INDEX IF NOT EXISTS paper_fills_order ON paper_fills(order_id)""",
)


class PaperStore:
    def __init__(self, path: Path, initial_cash: int) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            ensure_run_metadata(db, path, RunMode.PAPER)
            for statement in SCHEMA:
                db.execute(statement)
            db.execute(
                """INSERT OR IGNORE INTO paper_account
                   (id, schema_version, initial_cash, cash, realized, halted)
                   VALUES (1, 1, ?, ?, 0, 0)""",
                (initial_cash, initial_cash),
            )
            account = db.execute("SELECT schema_version FROM paper_account WHERE id = 1").fetchone()
            if account[0] != 1:
                raise PaperError("지원하지 않는 모의 계좌 저장 버전입니다.")

    @contextmanager
    def transaction(self, *, write: bool = True) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
