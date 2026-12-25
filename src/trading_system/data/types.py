import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from enum import StrEnum

KST = timezone(timedelta(hours=9))


class DataError(RuntimeError):
    """A data request or storage operation could not complete."""


class DataCanceled(DataError):
    """The user stopped collection."""


class DataSet(StrEnum):
    RAW_PRICE = "candles"
    ADJUSTED_PRICE = "adjusted-candles"
    FLOW = "investor-flow"
    MASTER = "stock-master"
    DETAILS = "stock-details"
    BENCHMARK = "benchmark-candles"


type Cell = str | int | bool | date | datetime | Decimal | None
type DataRow = dict[str, Cell]


def kr_symbol(value: str) -> str:
    normalized = value.strip().upper()
    if not re.fullmatch(r"[0-9A-Z]{6}", normalized):
        raise DataError("국내 종목코드는 영문과 숫자로 된 6자리입니다.")
    return normalized


@dataclass(frozen=True, slots=True)
class DateSpan:
    start: date
    end: date

    def __post_init__(self) -> None:
        if self.end < self.start:
            raise DataError("시작일이 종료일보다 늦습니다.")
