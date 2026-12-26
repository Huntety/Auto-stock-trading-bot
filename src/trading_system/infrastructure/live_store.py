import json
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path

from trading_system.domain.live import Dispatch, DispatchStatus, LiveError, LiveSnapshot
from trading_system.domain.trading import RunMode
from trading_system.infrastructure.state import ensure_run_metadata


def unpack(row: sqlite3.Row) -> Dispatch:
    columns = row.keys()
    return Dispatch(
        row["key"],
        row["action"],
        DispatchStatus(row["status"]),
        row["broker_id"],
        date.fromisoformat(row["session"]),
        row["message"],
        row["observed_status"] if "observed_status" in columns else None,
        row["observed_filled"] if "observed_filled" in columns else None,
    )


class LiveStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            ensure_run_metadata(db, path, RunMode.LIVE)
            db.execute("""CREATE TABLE IF NOT EXISTS live_guard (
                       id INTEGER PRIMARY KEY CHECK(id=1), stopped INTEGER NOT NULL)""")
            db.execute("INSERT OR IGNORE INTO live_guard VALUES (1,0)")
            db.execute("""CREATE TABLE IF NOT EXISTS live_dispatch (
                account TEXT NOT NULL, key TEXT NOT NULL, action TEXT NOT NULL,
                request TEXT NOT NULL, session TEXT NOT NULL, buy_won INTEGER NOT NULL,
                status TEXT NOT NULL, broker_id TEXT, message TEXT NOT NULL,
                PRIMARY KEY (account, key))""")
            db.execute("""CREATE TABLE IF NOT EXISTS live_observed (
                account TEXT NOT NULL, broker_id TEXT NOT NULL, status TEXT NOT NULL,
                filled TEXT NOT NULL, checked_at TEXT NOT NULL,
                PRIMARY KEY (account, broker_id))""")

    @contextmanager
    def transaction(self, *, write: bool = True) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    def stop(self) -> None:
        with self.transaction() as db:
            db.execute("UPDATE live_guard SET stopped=1 WHERE id=1")

    def stopped(self) -> bool:
        with self.transaction(write=False) as db:
            return bool(db.execute("SELECT stopped FROM live_guard WHERE id=1").fetchone()[0])

    def list(self, account: str) -> tuple[Dispatch, ...]:
        with self.transaction(write=False) as db:
            return tuple(
                unpack(row)
                for row in db.execute(
                    """SELECT d.*, o.status AS observed_status, o.filled AS observed_filled
                       FROM live_dispatch d LEFT JOIN live_observed o
                         ON o.account=d.account AND o.broker_id=d.broker_id
                       WHERE d.account=? ORDER BY d.rowid DESC""",
                    (account,),
                )
            )

    def reconcile(self, account: str, snapshot: LiveSnapshot) -> None:
        by_id = snapshot.orders_by_id()
        stamp = snapshot.checked_at.isoformat()
        terminal = {"FILLED", "CANCELED", "REJECTED", "REPLACED"}
        with self.transaction() as db:
            known = db.execute(
                "SELECT DISTINCT broker_id FROM live_dispatch WHERE account=? AND status=?",
                (account, DispatchStatus.ACKNOWLEDGED),
            )
            for (broker_id,) in known:
                order = by_id.get(broker_id)
                if order is None:
                    continue
                prior = db.execute(
                    "SELECT * FROM live_observed WHERE account=? AND broker_id=?",
                    (account, broker_id),
                ).fetchone()
                if prior is not None and (
                    prior["checked_at"] > stamp
                    or Decimal(prior["filled"]) > order.filled
                    or (prior["status"] in terminal and order.status not in terminal)
                ):
                    continue
                db.execute(
                    """INSERT INTO live_observed VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT(account, broker_id) DO UPDATE SET
                       status=excluded.status, filled=excluded.filled,
                       checked_at=excluded.checked_at""",
                    (account, broker_id, order.status, str(order.filled), stamp),
                )

    def lookup(self, account: str, key: str, request: Mapping[str, object]) -> Dispatch | None:
        with self.transaction(write=False) as db:
            return self._check(db, account, key, json.dumps(request, sort_keys=True))

    def begin(
        self,
        account: str,
        key: str,
        action: str,
        request: Mapping[str, object],
        *,
        session: date,
        buy_won: int = 0,
        max_day_buy: int = 0,
    ) -> Dispatch | None:
        payload = json.dumps(request, sort_keys=True)
        with self.transaction() as db:
            existing = self._check(db, account, key, payload)
            if existing is not None:
                return existing
            if action == "SUBMIT":
                if db.execute("SELECT stopped FROM live_guard WHERE id=1").fetchone()[0]:
                    raise LiveError("비상 신규 주문 중지 상태입니다.")
                uncertain = db.execute(
                    "SELECT 1 FROM live_dispatch WHERE account=? AND status=? LIMIT 1",
                    (account, DispatchStatus.UNKNOWN),
                ).fetchone()
                if uncertain:
                    raise LiveError("결과가 불명확한 주문이 있어 신규 주문을 보류합니다.")
                total = db.execute(
                    """SELECT COALESCE(SUM(buy_won),0) FROM live_dispatch
                       WHERE account=? AND session=? AND status<>?""",
                    (account, session.isoformat(), DispatchStatus.REJECTED),
                ).fetchone()[0]
                if total + buy_won > max_day_buy:
                    raise LiveError("승인된 일일 매수 요청 한도를 초과합니다.")
            db.execute(
                "INSERT INTO live_dispatch VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?)",
                (
                    account,
                    key,
                    action,
                    payload,
                    session.isoformat(),
                    buy_won,
                    DispatchStatus.UNKNOWN,
                    "응답 대기 또는 결과 확인 필요",
                ),
            )
        return None

    def finish(
        self,
        account: str,
        key: str,
        status: DispatchStatus,
        broker_id: str | None,
        message: str,
    ) -> Dispatch:
        with self.transaction() as db:
            db.execute(
                """UPDATE live_dispatch SET status=?, broker_id=?, message=?
                         WHERE account=? AND key=? AND status=?""",
                (status, broker_id, message, account, key, DispatchStatus.UNKNOWN),
            )
            return unpack(
                db.execute(
                    "SELECT * FROM live_dispatch WHERE account=? AND key=?", (account, key)
                ).fetchone()
            )

    def _check(
        self,
        db: sqlite3.Connection,
        account: str,
        key: str,
        payload: str,
    ) -> Dispatch | None:
        row = db.execute(
            "SELECT * FROM live_dispatch WHERE account=? AND key=?", (account, key)
        ).fetchone()
        if row is None:
            return None
        if row["request"] != payload:
            raise LiveError("같은 주문 ID의 요청 내용이 저장된 요청과 다릅니다.")
        return unpack(row)
