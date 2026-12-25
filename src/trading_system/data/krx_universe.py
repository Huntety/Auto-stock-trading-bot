import gzip
import http.client
import json
from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta
from os import environ
from pathlib import Path
from threading import Event
from typing import cast

from dotenv import dotenv_values

from trading_system.application.monthly_universe import MonthlyInputs, previous_month
from trading_system.data.types import DataCanceled, DataError, kr_symbol
from trading_system.data.universe_files import atomic_json, read_statuses
from trading_system.domain.market import Market, TradingStatus
from trading_system.domain.universe import Listing, SecurityType, Turnover, UniversePolicy

HOST = "data-dbg.krx.co.kr"
TRADES = {Market.KOSPI: "stk_bydd_trd", Market.KOSDAQ: "ksq_bydd_trd"}
MASTER = {Market.KOSPI: "stk_isu_base_info", Market.KOSDAQ: "ksq_isu_base_info"}
DAY = timedelta(days=1)
type KrxRows = list[dict[str, str]]
type KrxRequest = Callable[[str, date, Event], KrxRows]


def load_krx_key(home: Path) -> str:
    local = dotenv_values(home / ".env", interpolate=False, encoding="utf-8-sig")
    return (environ.get("KRX_AUTH_KEY", local.get("KRX_AUTH_KEY") or "")).strip()


def parsed_rows(payload: object) -> KrxRows:
    if not isinstance(payload, dict) or not isinstance(rows := payload.get("OutBlock_1"), list):
        raise DataError("KRX 응답에 데이터 목록이 없습니다. API별 승인과 조회일을 확인하세요.")
    if any(
        not isinstance(row, dict) or any(not isinstance(value, str) for value in row.values())
        for row in rows
    ):
        raise DataError("KRX 응답에 잘못된 행이 있습니다.")
    return cast(KrxRows, rows)


class KrxClient:
    def __init__(self, key: str) -> None:
        self._key = key
        self._connection = http.client.HTTPSConnection(HOST, timeout=12)

    def close(self) -> None:
        self._connection.close()

    def get(self, api: str, day: date, stop: Event) -> KrxRows:
        if api not in {*TRADES.values(), *MASTER.values()}:
            raise DataError("지원하지 않는 KRX 데이터입니다.")
        path = f"/svc/apis/sto/{api}?basDd={day:%Y%m%d}"
        for attempt in range(3):
            if stop.wait(0.2 if not attempt else 2 ** (attempt - 1)):
                raise DataCanceled("KRX 수집을 중지했습니다.")
            try:
                self._connection.request(
                    "GET",
                    path,
                    headers={
                        "AUTH_KEY": self._key,
                        "Accept": "application/json",
                        "Accept-Encoding": "gzip",
                    },
                )
                response = self._connection.getresponse()
                body = response.read()
            except (OSError, http.client.HTTPException) as error:
                self._connection.close()
                if attempt == 2:
                    raise DataError("KRX 서버에 연결할 수 없습니다.") from error
                continue
            if response.status in (401, 403):
                raise DataError(
                    f"KRX HTTP {response.status}. 인증키와 해당 API 이용 승인을 확인하세요."
                )
            if response.status in (429, 500, 502, 503, 504) and attempt < 2:
                continue
            if response.status != 200:
                raise DataError(f"KRX HTTP {response.status} · {day} · {api}")
            try:
                if response.getheader("Content-Encoding", "").lower() == "gzip":
                    body = gzip.decompress(body)
                return parsed_rows(json.loads(body))
            except (ValueError, OSError, EOFError) as error:
                raise DataError("KRX 응답을 JSON으로 읽을 수 없습니다.") from error
        raise DataError("KRX 호출 한도 또는 서버 오류로 수집하지 못했습니다.")


def issue_type(row: dict[str, str]) -> SecurityType:
    group = row["SECUGRP_NM"]
    kind = row["KIND_STKCERT_TP_NM"]
    name = row["ISU_NM"]
    if any(marker in group for marker in ("ETF", "상장지수펀드")):
        return SecurityType.ETF
    if any(marker in group for marker in ("ETN", "상장지수증권")):
        return SecurityType.ETN
    if any(
        marker in value
        for value in (group, row["SECT_TP_NM"], name.upper())
        for marker in ("스팩", "기업인수목적", "SPAC")
    ):
        return SecurityType.SPAC
    if "우선" in kind or "우선" in group:
        return SecurityType.PREFERRED
    if kind == "보통주" and group in ("주권", "주식", "일반주권", "외국주권"):
        return SecurityType.COMMON
    return SecurityType.OTHER


def krx_listing(market: Market, row: dict[str, str]) -> Listing:
    if row["MKT_TP_NM"] != market.value:
        raise DataError("KRX 종목 기본정보의 시장이 요청 시장과 다릅니다.")
    sector = row["SECT_TP_NM"]
    status = TradingStatus.WATCHLIST if "관리종목" in sector else TradingStatus.UNKNOWN
    return Listing(
        market,
        kr_symbol(row["ISU_SRT_CD"]),
        row["ISU_NM"],
        date.fromisoformat(row["LIST_DD"]),
        issue_type(row),
        status,
    )


def krx_trade(market: Market, day: date, row: dict[str, str]) -> Turnover:
    if row["MKT_NM"] != market.value or row["BAS_DD"] != day.strftime("%Y%m%d"):
        raise DataError("KRX 거래대금 응답의 일자 또는 시장이 요청과 다릅니다.")
    amount = row["ACC_TRDVAL"].strip().replace(",", "")
    return Turnover(
        market, kr_symbol(row["ISU_CD"]), day, int(amount) if amount not in ("", "-") else None
    )


class KrxUniverseLoader:
    def __init__(self, request: KrxRequest, cache: Path, policy: UniversePolicy) -> None:
        self._request = request
        self._cache = cache
        self._policy = policy

    def _rows(self, api: str, day: date, stop: Event) -> KrxRows:
        if stop.is_set():
            raise DataCanceled("KRX 수집을 중지했습니다.")
        path = self._cache / api / f"{day.isoformat()}.json"
        if path.exists():
            try:
                return parsed_rows(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError) as error:
                raise DataError(f"로컬 KRX 저장 파일을 읽을 수 없습니다. {day} · {api}") from error
        rows = self._request(api, day, stop)
        atomic_json(path, {"OutBlock_1": rows})
        return rows

    def load(
        self,
        month: date,
        stop: Event,
        status_csv: bytes | None,
        report: Callable[[int, int, date], None],
    ) -> MonthlyInputs:
        required = max(self._policy.window, self._policy.minimum_listing_sessions)
        day = month - DAY
        oldest_allowed = month - timedelta(days=required * 3 + 60)
        calendar: list[date] = []
        turnover: list[Turnover] = []
        try:
            while len(calendar) < required and day >= oldest_allowed:
                if day.weekday() < 5:
                    trades = {market: self._rows(TRADES[market], day, stop) for market in Market}
                    if any(trades.values()):
                        if not all(trades.values()):
                            raise DataError(
                                f"{day}의 두 시장 중 한 곳의 거래자료가 누락되었습니다."
                            )
                        if len(calendar) < self._policy.window:
                            turnover.extend(
                                krx_trade(market, day, row)
                                for market, rows in trades.items()
                                for row in rows
                            )
                        calendar.append(day)
                        report(len(calendar), required, day)
                day -= DAY
            if len(calendar) < required or calendar[0] < previous_month(month):
                raise DataError(
                    "직전 달 기준일 또는 상장 거래일 계산에 필요한 KRX 자료가 없습니다."
                )
            cutoff = calendar[0]
            status = read_statuses(status_csv, cutoff) if status_csv is not None else {}
            stocks = [
                krx_listing(market, row)
                for market in Market
                for row in self._rows(MASTER[market], cutoff, stop)
            ]
            known = {(stock.market, stock.symbol) for stock in stocks}
            if status.keys() - known:
                raise DataError("상태 CSV에 기준일 KRX 종목 목록에 없는 코드가 있습니다.")
            listings = [
                replace(stock, status=status.get((stock.market, stock.symbol), stock.status))
                if stock.status is TradingStatus.UNKNOWN
                else stock
                for stock in stocks
            ]
        except (KeyError, ValueError) as error:
            raise DataError(
                "KRX 응답의 종목코드, 날짜 또는 거래대금 필드를 읽을 수 없습니다."
            ) from error
        return MonthlyInputs(cutoff, calendar, listings, turnover, "KRX Open API")
