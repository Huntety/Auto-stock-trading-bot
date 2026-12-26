from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, date, datetime, time
from decimal import Decimal, InvalidOperation
from threading import Event
from typing import cast

from trading_system.data.toss_http import TossClient, json_object
from trading_system.data.types import KST, DataError, DataRow, DataSet, DateSpan, kr_symbol
from trading_system.domain.market import DailyBar, Instrument, Market, TradingStatus

type RawSink = Callable[[str, Mapping[str, str | int], datetime, bytes], None]
SOURCE = "TOSS_OPEN_API"


def objects(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list):
        raise DataError("토스증권 응답에서 목록을 찾을 수 없습니다.")
    return [json_object(item) for item in value]


def text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DataError("토스증권 응답에 필요한 문자열 필드가 비어 있습니다.")
    return value


def decimal(value: object) -> Decimal:
    try:
        number = Decimal(text(value))
    except InvalidOperation as error:
        raise DataError("토스증권 응답의 가격 또는 수량 형식이 올바르지 않습니다.") from error
    if not number.is_finite():
        raise DataError("가격과 수량은 유한한 값이어야 합니다.")
    return number


def integer(value: object) -> int:
    number = decimal(value)
    if number != number.to_integral_value() or not -(2**63) <= number < 2**63:
        raise DataError("토스증권 응답의 수량은 64비트 정수 범위여야 합니다.")
    return int(number)


def instant(value: object) -> datetime:
    try:
        result = datetime.fromisoformat(text(value))
    except ValueError as error:
        raise DataError("토스증권 응답의 시각 형식이 올바르지 않습니다.") from error
    if result.utcoffset() is None:
        raise DataError("토스증권 응답의 시각에 시간대가 없습니다.")
    return result


def calendar_date(value: object) -> date:
    try:
        return date.fromisoformat(text(value))
    except ValueError as error:
        raise DataError("토스증권 응답의 날짜 형식이 올바르지 않습니다.") from error


def stock_details(item: dict[str, object]) -> Instrument:
    symbol = kr_symbol(text(item.get("symbol")))
    try:
        market = Market(text(item.get("market")))
    except ValueError as error:
        raise DataError(f"{symbol}은 KOSPI·KOSDAQ 종목이 아닙니다.") from error
    if item.get("currency") != "KRW":
        raise DataError(f"{symbol}의 통화가 KRW가 아닙니다.")
    detail = json_object(item["koreanMarketDetail"]) if item.get("koreanMarketDetail") else {}
    status = {
        "ACTIVE": TradingStatus.ACTIVE,
        "DELISTED": TradingStatus.DELISTED,
    }.get(text(item.get("status")), TradingStatus.UNKNOWN)
    if detail.get("liquidationTrading") is True:
        status = TradingStatus.LIQUIDATION
    elif detail.get("krxTradingSuspended") is True:
        status = TradingStatus.SUSPENDED
    return Instrument(symbol=symbol, name=text(item.get("name")), market=market, status=status)


class TossDataProvider:
    def __init__(self, client: TossClient, archive: RawSink) -> None:
        self._client = client
        self._archive = archive

    def _get(
        self,
        path: str,
        params: dict[str, str | int],
        group: str,
        stop: Event,
    ) -> tuple[object, datetime]:
        result, raw = self._client.get(path, params, group=group, stop=stop)
        now = datetime.now(UTC)
        self._archive(path, params, now, raw)
        return result, now

    def master(self, market: Market, stop: Event) -> list[DataRow]:
        result, collected = self._get(
            "/api/v1/stocks/all",
            {
                "market": market.value,
                "status": "ACTIVE",
                "securityType": "STOCK",
                "commonShare": "true",
            },
            "master",
            stop,
        )
        rows: list[DataRow] = []
        for item in objects(result):
            if item.get("securityType") != "STOCK" or item.get("isCommonShare") is not True:
                raise DataError("응답에 보통주 조건과 일치하지 않는 종목이 있습니다.")
            rows.append(
                {
                    "key": kr_symbol(text(item.get("symbol"))),
                    "name": text(item.get("name")),
                    "market": market.value,
                    "isin": text(item.get("isinCode")),
                    "session": collected.astimezone(KST).date(),
                    "collected_at": collected,
                    "available_at": collected,
                    "source": SOURCE,
                }
            )
        return rows

    def details(self, symbol: str, stop: Event) -> tuple[Instrument, DataRow]:
        result, collected = self._get("/api/v1/stocks", {"symbols": symbol}, "stock", stop)
        item = next((entry for entry in objects(result) if entry.get("symbol") == symbol), None)
        if item is None:
            raise DataError(f"{symbol}의 종목 기준정보가 없습니다.")
        instrument = stock_details(item)
        shares = item.get("sharesOutstanding")
        return instrument, {
            "key": symbol,
            "name": instrument.name,
            "market": instrument.market.value,
            "status": instrument.status.value,
            "security_type": text(item.get("securityType")),
            "common_share": cast(bool, item["isCommonShare"])
            if type(item.get("isCommonShare")) is bool
            else None,
            "listed_from": calendar_date(item["listDate"]) if item.get("listDate") else None,
            "shares_outstanding": None if shares is None else integer(shares),
            "session": collected.astimezone(KST).date(),
            "collected_at": collected,
            "available_at": collected,
            "source": SOURCE,
        }

    def _pages(
        self,
        path: str,
        params: dict[str, str | int],
        page_key: str,
        cursor_key: str,
        query_key: str,
        group: str,
        stop: Event,
    ) -> Iterator[tuple[list[dict[str, object]], datetime]]:
        seen = {params[query_key]}
        for _ in range(250):
            result, collected = self._get(path, params, group, stop)
            obj = json_object(result)
            page = objects(obj.get(page_key))
            if not page:
                return
            yield page, collected
            cursor = obj.get(cursor_key)
            if cursor is None:
                return
            value = text(cursor)
            if value in seen:
                raise DataError("토스증권의 페이지 커서가 반복되어 수집을 중단했습니다.")
            seen.add(value)
            params[query_key] = value
        raise DataError("페이지 한도에 도달했습니다. 날짜 구간을 나누어 다시 실행하세요.")

    def fetch(
        self,
        instrument: Instrument,
        dataset: DataSet,
        span: DateSpan,
        stop: Event,
    ) -> Iterator[list[DataRow]]:
        symbol = kr_symbol(instrument.symbol)
        if dataset is DataSet.FLOW:
            pages = self._pages(
                f"/api/v1/stocks/{symbol}/investor-trading",
                {
                    "count": 1 if span.start == span.end else 100,
                    "until": span.end.isoformat(),
                },
                "records",
                "nextUntil",
                "until",
                "flow",
                stop,
            )
        elif dataset in (DataSet.RAW_PRICE, DataSet.ADJUSTED_PRICE):
            pages = self._pages(
                "/api/v1/candles",
                {
                    "symbol": symbol,
                    "interval": "1d",
                    "count": 1 if span.start == span.end else 200,
                    **self._candle_cutoff(span),
                    "adjusted": "true" if dataset is DataSet.ADJUSTED_PRICE else "false",
                },
                "candles",
                "nextBefore",
                "before",
                "chart",
                stop,
            )
        else:
            raise DataError("지원하지 않는 수집 방식입니다.")

        for page, collected in pages:
            rows: list[DataRow] = []
            oldest = date.max
            for item in page:
                session = (
                    calendar_date(item.get("date"))
                    if dataset is DataSet.FLOW
                    else instant(item.get("timestamp")).astimezone(KST).date()
                )
                oldest = min(oldest, session)
                if not span.start <= session <= span.end:
                    continue
                common: DataRow = {
                    "key": session.isoformat(),
                    "session": session,
                    "collected_at": collected,
                    "source": SOURCE,
                }
                if dataset is DataSet.FLOW:
                    row = self._flow_row(item, common)
                else:
                    row = self._bar_row(item, common, instrument, session, collected)
                rows.append(row)
            if rows:
                yield rows
            if oldest <= span.start:
                return

    @staticmethod
    def _candle_cutoff(span: DateSpan) -> dict[str, str]:
        if span.end == datetime.now(KST).date():
            return {}
        return {"before": datetime.combine(span.end, time.max, KST).isoformat(timespec="seconds")}

    def benchmark(self, market: Market, span: DateSpan, stop: Event) -> Iterator[list[DataRow]]:
        pages = self._pages(
            f"/api/v1/market-indicators/{market.value}/candles",
            {
                "interval": "1d",
                "count": 200,
                **self._candle_cutoff(span),
            },
            "candles",
            "nextBefore",
            "before",
            "indicator-chart",
            stop,
        )
        instrument = Instrument(market.value, market, market.value, TradingStatus.ACTIVE)
        for page, collected in pages:
            rows: list[DataRow] = []
            oldest = date.max
            for item in page:
                session = instant(item.get("timestamp")).astimezone(KST).date()
                oldest = min(oldest, session)
                if span.start <= session <= span.end:
                    rows.append(
                        self._bar_row(
                            item,
                            {
                                "key": session.isoformat(),
                                "session": session,
                                "collected_at": collected,
                                "source": SOURCE,
                            },
                            instrument,
                            session,
                            collected,
                            index=True,
                        )
                    )
            if rows:
                yield rows
            if oldest <= span.start:
                return

    @staticmethod
    def _flow_row(item: dict[str, object], common: DataRow) -> DataRow:
        updated = instant(item.get("updatedAt")).astimezone(UTC)
        row = {**common, "available_at": updated}
        for field in ("individual", "foreigner", "institution", "otherCorporation"):
            investor = item.get(field)
            values = json_object(investor) if investor is not None else {}
            for key in ("buyVolume", "sellVolume", "netBuyVolume"):
                volume = values.get(key)
                value = None if volume is None else integer(volume)
                if value is not None and key != "netBuyVolume" and value < 0:
                    raise DataError("매수·매도 거래량은 음수가 될 수 없습니다.")
                row[f"{field}_{key}"] = value
        return row

    @staticmethod
    def _bar_row(
        item: dict[str, object],
        common: DataRow,
        instrument: Instrument,
        session: date,
        collected: datetime,
        *,
        index: bool = False,
    ) -> DataRow:
        if not index and item.get("currency") != "KRW":
            raise DataError("국내 일봉의 통화가 KRW가 아닙니다.")
        try:
            bar = DailyBar(
                instrument=instrument,
                session=session,
                available_at=collected,
                collected_at=collected,
                source=SOURCE,
                open=decimal(item.get("openPrice")),
                high=decimal(item.get("highPrice")),
                low=decimal(item.get("lowPrice")),
                close=decimal(item.get("closePrice")),
                volume=integer(item.get("volume")),
            )
        except ValueError as error:
            raise DataError(
                f"{instrument.symbol} {session} 일봉의 가격 또는 거래량이 유효하지 않습니다."
            ) from error
        return {
            **common,
            "available_at": bar.available_at,
            "open": bar.open,
            "high": bar.high,
            "low": bar.low,
            "close": bar.close,
            "volume": bar.volume,
        }
