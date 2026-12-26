import json
import re
from collections import defaultdict
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from threading import Event

from trading_system.application.monthly_universe import MonthlyInputs, previous_month
from trading_system.data.public_data_http import PublicDataset, Rows, row_objects
from trading_system.data.types import KST, DataCanceled, DataError, kr_symbol
from trading_system.data.universe_files import atomic_json, read_statuses
from trading_system.domain.market import Market, TradingStatus
from trading_system.domain.universe import Listing, SecurityType, Turnover, UniversePolicy

SOURCE = "금융위원회 공공데이터포털"
CACHE = "public-data-cache"
DAY = timedelta(days=1)
type PublicDataRequest = Callable[[PublicDataset, date, Event], Rows]


def field(row: dict[str, object], name: str) -> str:
    value = row.get(name)
    if value is None:
        return ""
    if type(value) not in (str, int):
        raise DataError(f"공공데이터포털의 {name} 값 형식이 올바르지 않습니다.")
    return str(value).strip()


def symbol(row: dict[str, object]) -> str:
    code = field(row, "srtnCd")
    return kr_symbol(code[1:] if len(code) == 7 and code.startswith("A") else code)


def market_of(row: dict[str, object]) -> Market | None:
    name = field(row, "mrktCtg")
    if name in ("KOSPI", "KOSDAQ"):
        return Market(name)
    if name in ("KONEX", "기타", "ETC"):
        return None
    raise DataError("공공데이터포털 응답의 시장구분(mrktCtg)을 확인하세요.")


def public_turnover(rows: Rows, day: date) -> list[Turnover]:
    result = []
    keys = set()
    for row in rows:
        market = market_of(row)
        if market is None:
            continue
        code = symbol(row)
        amount = field(row, "trPrc").replace(",", "")
        if (market, code) in keys:
            raise DataError(f"공공데이터포털 시세에 동일 시장의 종목이 중복되었습니다. {day}")
        if amount not in ("", "-") and (not amount.isascii() or not amount.isdecimal()):
            raise DataError(f"공공데이터포털 거래대금(trPrc)을 읽을 수 없습니다. {day}")
        keys.add((market, code))
        result.append(Turnover(market, code, day, int(amount) if amount not in ("", "-") else None))
    return result


def price_cache_path(cache: Path, day: date) -> Path:
    return cache / PublicDataset.PRICES.name.lower() / f"{day.isoformat()}.json"


def cached_rows(path: Path, day: date, dataset: PublicDataset) -> Rows:
    try:
        rows = row_objects(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError) as error:
        raise DataError(f"공공데이터포털 캐시를 읽을 수 없습니다. {dataset.label} {day}") from error
    if any(field(row, "basDt") != day.strftime("%Y%m%d") for row in rows):
        raise DataError(f"공공데이터포털 응답의 기준일이 요청과 다릅니다. {dataset.label} {day}")
    return rows


def security_type(name: str, kind: str) -> SecurityType:
    if any(marker in name.upper() for marker in ("SPAC", "스팩", "기업인수목적")):
        return SecurityType.SPAC
    if kind == "보통주":
        return SecurityType.COMMON
    if "우선" in kind:
        return SecurityType.PREFERRED
    return SecurityType.OTHER


def issuance_metadata(rows: Rows) -> dict[str, set[tuple[str, date, date | None]]]:
    result: dict[str, set[tuple[str, date, date | None]]] = defaultdict(set)
    for row in rows:
        isin = field(row, "isinCd")
        kind = field(row, "scrsItmsKcdNm")
        listed = field(row, "lstgDt")
        delisted = field(row, "lstgAbolDt")
        if (
            not re.fullmatch(r"[A-Z0-9]{12}", isin)
            or not kind
            or listed in ("", "00000000", "NULL")
        ):
            continue
        try:
            listed_day = date.fromisoformat(listed)
            end = (
                None if delisted in ("", "00000000", "NULL", "-") else date.fromisoformat(delisted)
            )
        except ValueError:
            continue
        result[isin].add((kind, listed_day, end))
    return result


class PublicUniverseLoader:
    def __init__(self, request: PublicDataRequest, cache: Path, policy: UniversePolicy) -> None:
        self._request = request
        self._cache = cache
        self._policy = policy

    def _rows(self, dataset: PublicDataset, day: date, stop: Event) -> Rows:
        if stop.is_set():
            raise DataCanceled("공공데이터포털 수집을 중지했습니다.")
        path = self._cache / dataset.name.lower() / f"{day.isoformat()}.json"
        if path.exists():
            return cached_rows(path, day, dataset)
        rows = self._request(dataset, day, stop)
        if any(field(row, "basDt") != day.strftime("%Y%m%d") for row in rows):
            raise DataError(
                f"공공데이터포털 응답의 기준일이 요청과 다릅니다. {dataset.label} {day}"
            )
        if rows:
            atomic_json(path, rows)
        return rows

    def load(
        self,
        month: date,
        stop: Event,
        status_csv: bytes | None,
        report: Callable[[int, int, date], None],
    ) -> MonthlyInputs:
        if month.day != 1 or month > datetime.now(KST).date():
            raise DataError("현재 또는 과거의 적용월을 지정하세요.")
        required = max(self._policy.window, self._policy.minimum_listing_sessions)
        sessions: list[date] = []
        turnover: list[Turnover] = []
        day = month - DAY
        oldest = month - timedelta(days=required * 3 + 60)
        while len(sessions) < required and day >= oldest:
            if day.weekday() < 5:
                prices = public_turnover(self._rows(PublicDataset.PRICES, day, stop), day)
                markets = {row.market for row in prices}
                if markets and markets != set(Market):
                    raise DataError(f"{day}의 공공데이터포털 주식시세에 한 시장만 있습니다.")
                if prices:
                    if len(sessions) < self._policy.window:
                        turnover.extend(prices)
                    sessions.append(day)
                    report(len(sessions), required, day)
            day -= DAY
        if len(sessions) < required or sessions[0] < previous_month(month):
            raise DataError("직전 월 기준일 또는 상장 기간에 필요한 거래일 자료가 부족합니다.")
        cutoff = sessions[0]
        listings, incomplete = self._listings(cutoff, turnover, status_csv, stop)
        return MonthlyInputs(cutoff, sessions, listings, turnover, SOURCE, incomplete)

    def _listings(
        self, cutoff: date, turnover: list[Turnover], status_csv: bytes | None, stop: Event
    ) -> tuple[list[Listing], bool]:
        master = self._rows(PublicDataset.LISTINGS, cutoff, stop)
        issued = self._rows(PublicDataset.ISSUANCE, cutoff, stop)
        if not master or not issued:
            raise DataError(f"{cutoff} 기준 상장종목 또는 주식발행 자료가 없습니다.")
        statuses = read_statuses(status_csv, cutoff) if status_csv is not None else {}
        metadata = issuance_metadata(issued)
        traded = {(row.market, row.symbol) for row in turnover if row.session == cutoff}
        incomplete = False
        records: list[Listing] = []
        known = set()
        for row in master:
            market = market_of(row)
            if market is None:
                continue
            code = symbol(row)
            key = market, code
            if key in known:
                raise DataError(
                    f"공공데이터포털 상장종목에 {market.value} {code}가 중복되었습니다."
                )
            known.add(key)
            name = field(row, "itmsNm")
            issue = metadata.get(field(row, "isinCd"), set())
            if not name or len(issue) != 1:
                incomplete |= key in traded
                continue
            kind, listed, delisted = next(iter(issue))
            if listed > cutoff:
                incomplete |= key in traded
                continue
            status = statuses.get(key, TradingStatus.UNKNOWN)
            if delisted is not None and delisted <= cutoff:
                status = TradingStatus.DELISTED
            records.append(Listing(market, code, name, listed, security_type(name, kind), status))
        if statuses.keys() - known:
            raise DataError("거래 상태 CSV에 기준일 상장종목 목록에 없는 코드가 있습니다.")
        return records, incomplete or bool(traded - known)
