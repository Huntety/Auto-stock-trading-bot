import csv
import json
from dataclasses import asdict
from datetime import date
from io import BytesIO, StringIO
from pathlib import Path
from typing import Any
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from trading_system.application.monthly_universe import MonthlyInputs
from trading_system.data.types import DataError, kr_symbol
from trading_system.domain.market import Market, TradingStatus
from trading_system.domain.universe import (
    Listing,
    SecurityType,
    Turnover,
    UniversePolicy,
    UniverseReason,
    UniverseRow,
    UniverseSnapshot,
)

MAX_CSV_SIZE = 50 * 1024 * 1024
BUNDLE_FILES = {"sessions.csv", "listings.csv", "turnover.csv"}


def atomic_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def csv_rows(blob: bytes, required: set[str], label: str) -> list[dict[str, str]]:
    if len(blob) > MAX_CSV_SIZE:
        raise DataError(f"{label} 크기가 50MiB를 초과합니다.")
    try:
        content = blob.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            content = blob.decode("cp949")
        except UnicodeDecodeError as error:
            raise DataError(f"{label}은 UTF-8 또는 CP949 형식이어야 합니다.") from error
    reader = csv.DictReader(StringIO(content), strict=True)
    try:
        fields = reader.fieldnames or []
        if len(fields) != len(set(fields)) or set(fields) != required:
            raise DataError(
                f"{label} 열 이름이 올바르지 않습니다. 필요 열 · {', '.join(sorted(required))}"
            )
        rows = []
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise DataError(f"{label} {reader.line_num}행의 열 개수가 올바르지 않습니다.")
            rows.append({key: value.strip() for key, value in row.items()})
        return rows
    except csv.Error as error:
        raise DataError(f"{label} CSV 형식을 읽을 수 없습니다.") from error


def read_statuses(blob: bytes, cutoff: date) -> dict[tuple[Market, str], TradingStatus]:
    rows = csv_rows(blob, {"as_of", "market", "symbol", "status"}, "status.csv")
    result: dict[tuple[Market, str], TradingStatus] = {}
    try:
        for row in rows:
            if date.fromisoformat(row["as_of"]) != cutoff:
                raise DataError("상태 CSV의 as_of는 선정 기준일과 일치해야 합니다.")
            key = Market(row["market"]), kr_symbol(row["symbol"])
            if key in result:
                raise DataError(f"상태 CSV에 {key[0]} {key[1]}이 중복되었습니다.")
            result[key] = TradingStatus(row["status"])
    except ValueError as error:
        raise DataError("상태 CSV의 날짜, 시장 또는 상태 값이 올바르지 않습니다.") from error
    return result


def read_bundle(blob: bytes) -> MonthlyInputs:
    try:
        with ZipFile(BytesIO(blob)) as archive:
            entries = archive.infolist()
            if {entry.filename for entry in entries} != BUNDLE_FILES or len(entries) != 3:
                raise DataError(
                    "ZIP 최상위에 sessions.csv, listings.csv, turnover.csv가 필요합니다."
                )
            if any(entry.file_size > MAX_CSV_SIZE for entry in entries):
                raise DataError("ZIP 안 CSV의 크기는 파일당 최대 50MiB입니다.")
            docs = {name: archive.read(name) for name in BUNDLE_FILES}
    except DataError:
        raise
    except (BadZipFile, OSError, RuntimeError, NotImplementedError) as error:
        raise DataError("입력 ZIP을 읽을 수 없습니다.") from error

    try:
        session_rows = csv_rows(docs["sessions.csv"], {"session"}, "sessions.csv")
        sessions = tuple(date.fromisoformat(row["session"]) for row in session_rows)
        if len(sessions) != len(set(sessions)):
            raise DataError("거래일 CSV에 중복 날짜가 있습니다.")
        stocks = csv_rows(
            docs["listings.csv"],
            {"as_of", "market", "symbol", "name", "listed_at", "security", "status"},
            "listings.csv",
        )
        cutoffs = {date.fromisoformat(row["as_of"]) for row in stocks}
        if len(cutoffs) != 1:
            raise DataError("종목 자료에는 단일 기준일의 두 시장 스냅샷이 필요합니다.")
        listing = [
            Listing(
                Market(row["market"]),
                kr_symbol(row["symbol"]),
                row["name"],
                date.fromisoformat(row["listed_at"]),
                SecurityType(row["security"]),
                TradingStatus(row["status"]),
            )
            for row in stocks
        ]
        values = csv_rows(
            docs["turnover.csv"], {"session", "market", "symbol", "turnover_krw"}, "turnover.csv"
        )
        turnover = [
            Turnover(
                Market(row["market"]),
                kr_symbol(row["symbol"]),
                date.fromisoformat(row["session"]),
                int(row["turnover_krw"]) if row["turnover_krw"] else None,
            )
            for row in values
        ]
        return MonthlyInputs(cutoffs.pop(), sessions, listing, turnover, "KRX 자료 ZIP")
    except ValueError as error:
        raise DataError(
            "ZIP의 날짜, 시장, 종목 유형, 상태 또는 거래대금 형식이 올바르지 않습니다."
        ) from error


class UniverseStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, month: date, *, preliminary: bool) -> Path:
        directory = "preview" if preliminary else "verified"
        return self.root / directory / f"{month:%Y-%m}.json"

    def months(self) -> tuple[date, ...]:
        result: set[date] = set()
        for directory in ("preview", "verified"):
            for path in (self.root / directory).glob("????-??.json"):
                try:
                    result.add(date.fromisoformat(f"{path.stem}-01"))
                except ValueError:
                    continue
        return tuple(sorted(result, reverse=True))

    def save(self, snapshot: UniverseSnapshot) -> None:
        output = self._path(snapshot.month, preliminary=snapshot.preliminary)
        atomic_json(output, {"schema": 1, **asdict(snapshot)})

    def load(self, month: date, *, preliminary: bool = False) -> UniverseSnapshot | None:
        path = self._path(month, preliminary=preliminary)
        if not path.exists():
            return None
        try:
            data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
            if data["schema"] != 1 or date.fromisoformat(data["month"]) != month:
                raise ValueError("incompatible universe snapshot")
            return UniverseSnapshot(
                month=month,
                cutoff=date.fromisoformat(data["cutoff"]),
                window_start=date.fromisoformat(data["window_start"]),
                source=data["source"],
                preliminary=data["preliminary"],
                policy=UniversePolicy(**data["policy"]),
                rows=tuple(
                    UniverseRow(
                        market=Market(row["market"]),
                        symbol=row["symbol"],
                        name=row["name"],
                        reason=UniverseReason(row["reason"]),
                        rank=row["rank"],
                        twice_median_won=row["twice_median_won"],
                        listing_sessions=row["listing_sessions"],
                        status=TradingStatus(row["status"]),
                    )
                    for row in data["rows"]
                ),
            )
        except (KeyError, TypeError, ValueError, OSError) as error:
            raise DataError(f"{month:%Y-%m} 유니버스 파일을 읽을 수 없습니다.") from error
