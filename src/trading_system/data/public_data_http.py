import http.client
import json
from datetime import date
from enum import StrEnum
from os import environ
from pathlib import Path
from threading import Event
from typing import cast
from urllib.parse import unquote, urlencode
from xml.etree import ElementTree

from dotenv import dotenv_values

from trading_system.data.types import DataCanceled, DataError

HOST = "apis.data.go.kr"
PAGE_SIZE = 4000
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
KEY_NAME = "DATA_GO_KR_SERVICE_KEY"
type Rows = list[dict[str, object]]


class PublicDataset(StrEnum):
    PRICES = "GetStockSecuritiesInfoService_V3/getStockPriceInfo_V3"
    LISTINGS = "GetKrxListedInfoService_V3/getItemInfo_V3"
    ISSUANCE = "GetStocIssuInfoService_V3/getItemBasiInfo_V3"

    @property
    def label(self) -> str:
        return {
            self.PRICES: "주식시세정보(15094808)",
            self.LISTINGS: "KRX상장종목정보(15094775)",
            self.ISSUANCE: "주식발행정보(15043423)",
        }[self]


def load_public_data_key(home: Path) -> str:
    local = dotenv_values(home / ".env", interpolate=False, encoding="utf-8-sig")
    return (environ.get(KEY_NAME, local.get(KEY_NAME) or "")).strip()


def row_objects(value: object) -> Rows:
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise DataError("공공데이터포털 응답의 항목 목록이 올바르지 않습니다.")
    return cast(Rows, value)


def portal_error(dataset: PublicDataset, code: str) -> DataError:
    if code in {"20", "29", "30", "31", "32", "401", "403"}:
        return DataError(f"{dataset.label} 인증 오류 ({code}). 인증키와 활용승인을 확인하세요.")
    if code in {"22", "23", "429"}:
        return DataError(f"{dataset.label} 호출 한도 오류 ({code}).")
    return DataError(f"{dataset.label} 공공데이터포털 오류 ({code}).")


def page_rows(body: bytes, dataset: PublicDataset, page: int) -> tuple[Rows, int]:
    try:
        payload = json.loads(body)
    except (UnicodeError, ValueError):
        try:
            xml = ElementTree.fromstring(body)
            code = xml.findtext(".//returnReasonCode") or xml.findtext(".//resultCode")
        except ElementTree.ParseError:
            code = None
        if code and code.isascii() and code.isdecimal():
            if code == "03":
                return [], 0
            raise portal_error(dataset, code) from None
        raise DataError(f"{dataset.label} 응답을 JSON으로 읽을 수 없습니다.") from None

    try:
        response = payload["response"]
        code = str(response["header"]["resultCode"])
        if code == "03":
            return [], 0
        if code not in {"0", "00"}:
            safe_code = code if code.isascii() and code.isdecimal() else "unknown"
            raise portal_error(dataset, safe_code)
        data = response["body"]
        count = int(data["totalCount"])
        if count < 0 or int(data["pageNo"]) != page:
            raise ValueError("invalid pagination")
        items = data.get("items")
        if count == 0 and items in (None, "", [], {}, {"item": []}):
            return [], 0
        rows = items["item"]
        return row_objects([rows] if isinstance(rows, dict) else rows), count
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError) as error:
        raise DataError(f"{dataset.label} 응답 구조가 올바르지 않습니다.") from error


class PublicDataClient:
    def __init__(self, key: str) -> None:
        if not key:
            raise DataError(f"프로젝트 .env에 {KEY_NAME}을 설정하세요.")
        self._key = unquote(key)
        self._connection = http.client.HTTPSConnection(HOST, timeout=15)

    def close(self) -> None:
        self._connection.close()

    def rows(self, dataset: PublicDataset, day: date, stop: Event) -> Rows:
        result: Rows = []
        total: int | None = None
        for page in range(1, 101):
            payload = self._get(dataset, day, page, stop)
            rows, count = page_rows(payload, dataset, page)
            if total is None:
                total = count
            if count != total or len(result) + len(rows) > total or (not rows and total):
                raise DataError(f"{dataset.label} 페이지별 자료 건수가 일치하지 않습니다. {day}")
            result.extend(rows)
            if len(result) == total:
                return result
        raise DataError(f"{dataset.label} 페이지 한도를 초과했습니다. {day}")

    def _get(self, dataset: PublicDataset, day: date, page: int, stop: Event) -> bytes:
        query = urlencode(
            {
                "serviceKey": self._key,
                "resultType": "json",
                "basDt": day.strftime("%Y%m%d"),
                "numOfRows": PAGE_SIZE,
                "pageNo": page,
            }
        )
        for attempt in range(3):
            if stop.wait(0.15 if not attempt else 2 ** (attempt - 1)):
                raise DataCanceled("공공데이터포털 수집을 중지했습니다.")
            try:
                self._connection.request(
                    "GET",
                    f"/1160100/{dataset.value}?{query}",
                    headers={"Accept": "application/json"},
                )
                response = self._connection.getresponse()
                body = response.read(MAX_RESPONSE_BYTES + 1)
            except (OSError, http.client.HTTPException):
                self._connection.close()
                if attempt == 2:
                    raise DataError("공공데이터포털 서버에 연결할 수 없습니다.") from None
                continue
            if len(body) > MAX_RESPONSE_BYTES:
                self._connection.close()
                raise DataError(f"{dataset.label} 응답 크기 제한을 초과했습니다.")
            if response.status in (429, 500, 502, 503, 504) and attempt < 2:
                continue
            if response.status != 200:
                raise portal_error(dataset, str(response.status))
            return body
        raise DataError(f"{dataset.label} 요청을 완료하지 못했습니다.")
