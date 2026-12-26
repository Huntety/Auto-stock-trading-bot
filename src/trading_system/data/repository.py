import json
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import duckdb
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from trading_system.data.types import DataError, DataRow, DataSet, DateSpan, kr_symbol
from trading_system.domain.market import Market

COMMON = [
    ("key", pa.string()),
    ("session", pa.date32()),
    ("available_at", pa.timestamp("us", tz="UTC")),
    ("collected_at", pa.timestamp("us", tz="UTC")),
    ("source", pa.string()),
]
OHLC = [(price, pa.decimal128(38, 18)) for price in ("open", "high", "low", "close")]
NAME = [("name", pa.string()), ("market", pa.string())]
SCHEMAS = {
    DataSet.RAW_PRICE: pa.schema([*COMMON, *OHLC, ("volume", pa.int64())]),
    DataSet.ADJUSTED_PRICE: pa.schema([*COMMON, *OHLC, ("volume", pa.int64())]),
    DataSet.BENCHMARK: pa.schema([*COMMON, *OHLC, ("volume", pa.int64())]),
    DataSet.FLOW: pa.schema(
        [
            *COMMON,
            *(
                (f"{investor}_{field}", pa.int64())
                for investor in ("individual", "foreigner", "institution", "otherCorporation")
                for field in ("buyVolume", "sellVolume", "netBuyVolume")
            ),
        ]
    ),
    DataSet.MASTER: pa.schema([*COMMON, *NAME, ("isin", pa.string())]),
    DataSet.DETAILS: pa.schema(
        [
            *COMMON,
            *NAME,
            ("status", pa.string()),
            ("security_type", pa.string()),
            ("common_share", pa.bool_()),
            ("listed_from", pa.date32()),
            ("shares_outstanding", pa.int64()),
        ]
    ),
}
DAY = timedelta(days=1)
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class ParquetRepository:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, dataset: DataSet, key: str) -> Path:
        name = (
            Market(key).value if dataset in (DataSet.MASTER, DataSet.BENCHMARK) else kr_symbol(key)
        )
        return self.root / "processed" / dataset.value / f"{name}.parquet"

    def keys(self, dataset: DataSet) -> list[str]:
        return sorted(p.stem for p in (self.root / "processed" / dataset.value).glob("*.parquet"))

    def sessions(self, dataset: DataSet, key: str) -> set[date]:
        path = self._path(dataset, key)
        if not path.is_file():
            return set()
        return set(pq.read_table(path, columns=["session"]).column("session").to_pylist())

    def archive(
        self, endpoint: str, params: Mapping[str, str | int], collected_at: datetime, body: bytes
    ) -> None:
        folder = self.root / "raw" / collected_at.date().isoformat()
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{uuid4().hex}.json"
        doc = {
            "source": "TOSS_OPEN_API",
            "schema": 1,
            "endpoint": endpoint,
            "query": dict(params),
            "collected_at": collected_at.isoformat(),
            "response": json.loads(body),
        }
        temp = path.with_suffix(".tmp")
        try:
            temp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)

    @contextmanager
    def collection_lock(self) -> Iterator[None]:
        self.root.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.root / "collection.lock.sqlite3", timeout=0.1)) as db:
            try:
                db.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as error:
                raise DataError(
                    "수집 폴더를 다른 작업이 사용 중이거나 잠금을 열 수 없습니다."
                ) from error
            yield

    def upsert(self, dataset: DataSet, key: str, rows: Sequence[DataRow]) -> None:
        if not rows:
            return
        path = self._path(dataset, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        existing: list[DataRow] = pq.read_table(path).to_pylist() if path.exists() else []
        if dataset is DataSet.MASTER:
            # A list is a snapshot; removed symbols must not reappear as current members.
            existing = []
        merged = {str(row["key"]): row for row in existing}
        columns = set(SCHEMAS[dataset].names) - {"available_at", "collected_at"}
        changed = False
        for row in rows:
            identity = str(row["key"])
            previous = merged.get(identity)
            if previous is not None and all(
                previous.get(name) == row.get(name) for name in columns
            ):
                # Repeated content was already observed. Keep its original point-in-time evidence.
                continue
            merged[identity] = row
            changed = True
        if not changed:
            return
        temp = path.with_name(f".{path.stem}.{uuid4().hex}.tmp")
        try:
            table = pa.Table.from_pylist(
                [merged[key] for key in sorted(merged)], schema=SCHEMAS[dataset]
            )
            pq.write_table(table, temp, compression="zstd")
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)

    def preview(self, dataset: DataSet, key: str, limit: int = 200) -> list[DataRow]:
        path = self._path(dataset, key)
        if not path.exists():
            return []
        try:
            with duckdb.connect(config={"threads": 1}) as db:
                result = db.execute(
                    "SELECT * REPLACE (epoch_us(available_at) AS available_at, "
                    "epoch_us(collected_at) AS collected_at) "
                    'FROM read_parquet(?) ORDER BY session DESC, "key" LIMIT ?',
                    [str(path), limit],
                )
                columns = [column[0] for column in result.description]
                rows: list[DataRow] = []
                for values in result.fetchall():
                    row: DataRow = dict(zip(columns, values, strict=True))
                    for field in ("available_at", "collected_at"):
                        micros = row.get(field)
                        if isinstance(micros, int):
                            row[field] = EPOCH + timedelta(microseconds=micros)
                    rows.append(row)
                return rows
        except duckdb.Error as error:
            raise DataError(f"{key} Parquet 파일을 읽을 수 없습니다.") from error

    @contextmanager
    def _coverage(self) -> Iterator[sqlite3.Connection]:
        self.root.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.root / "coverage.sqlite3")) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS coverage (dataset TEXT, symbol TEXT, start TEXT, "
                "end TEXT, PRIMARY KEY (dataset, symbol, start, end))"
            )
            yield db

    def missing(self, dataset: DataSet, key: str, span: DateSpan) -> list[DateSpan]:
        if not self._path(dataset, key).exists():
            return [span]
        with self._coverage() as db:
            saved = db.execute(
                "SELECT start, end FROM coverage WHERE dataset=? AND symbol=? "
                "AND end>=? AND start<=? ORDER BY start",
                (dataset.value, key, span.start.isoformat(), span.end.isoformat()),
            ).fetchall()
        cursor = span.start
        missing: list[DateSpan] = []
        for first, last in saved:
            start, end = date.fromisoformat(first), date.fromisoformat(last)
            if cursor < start:
                missing.append(DateSpan(cursor, start - DAY))
            if end >= span.end:
                return missing
            cursor = max(cursor, end + DAY)
        if cursor <= span.end:
            missing.append(DateSpan(cursor, span.end))
        return missing

    def mark_complete(self, dataset: DataSet, key: str, span: DateSpan) -> None:
        with self._coverage() as db:
            db.execute(
                "INSERT OR IGNORE INTO coverage VALUES (?, ?, ?, ?)",
                (dataset.value, key, span.start.isoformat(), span.end.isoformat()),
            )
