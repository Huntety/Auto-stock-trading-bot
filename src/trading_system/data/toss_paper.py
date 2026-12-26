from dataclasses import dataclass
from datetime import date, datetime
from threading import Event
from time import monotonic

from trading_system.data.toss_http import TossClient, json_object
from trading_system.data.toss_provider import instant, integer, objects, stock_details
from trading_system.data.types import KST, DataError, kr_symbol
from trading_system.domain.market import Instrument
from trading_system.domain.paper import PaperQuote


@dataclass(frozen=True, slots=True)
class RegularSession:
    start: datetime
    end: datetime

    def includes(self, stamp: datetime) -> bool:
        return self.start <= stamp < self.end


def best_level(levels: object, *, ask: bool) -> tuple[int | None, int]:
    rows = [(integer(item.get("price")), integer(item.get("volume"))) for item in objects(levels)]
    if any(price <= 0 or size < 0 for price, size in rows):
        raise DataError("토스증권 호가 가격과 잔량을 확인하세요.")
    active = [(price, size) for price, size in rows if size > 0]
    if not active:
        return None, 0
    selected = min(price for price, _ in active) if ask else max(price for price, _ in active)
    return selected, sum(size for price, size in active if price == selected)


class TossPaperFeed:
    """Read-only market-data adapter for a simulated brokerage."""

    def __init__(self, client: TossClient) -> None:
        self.client = client
        self._instruments: dict[str, tuple[float, Instrument]] = {}

    def regular_session(self, day: date) -> RegularSession | None:
        raw, _ = self.client.get(
            "/api/v1/market-calendar/KR",
            {"date": day.isoformat()},
            group="market-info",
            stop=Event(),
        )
        today = json_object(json_object(raw).get("today"))
        if today.get("date") != day.isoformat():
            raise DataError("토스증권 장 캘린더의 기준일이 다릅니다.")
        integrated = today.get("integrated")
        if integrated is None:
            return None
        market = json_object(integrated).get("regularMarket")
        if market is None:
            return None
        hours = json_object(market)
        start = instant(hours.get("startTime"))
        close = instant(hours.get("endTime"))
        end = instant(hours.get("singlePriceAuctionStartTime") or hours.get("endTime"))
        if not start < end <= close or any(
            stamp.astimezone(KST).date() != day for stamp in (start, end, close)
        ):
            raise DataError("토스증권 정규장 운영 시각이 올바르지 않습니다.")
        return RegularSession(start, end)

    def quote(self, symbol: str) -> PaperQuote:
        symbol = kr_symbol(symbol)
        stop = Event()
        now = monotonic()
        cached = self._instruments.get(symbol)
        if cached is None or now - cached[0] >= 60:
            result, _ = self.client.get(
                "/api/v1/stocks", {"symbols": symbol}, group="stock", stop=stop
            )
            item = next((item for item in objects(result) if item.get("symbol") == symbol), None)
            if item is None:
                raise DataError(f"{symbol}의 국내 종목 기준정보가 없습니다.")
            instrument = stock_details(item)
            if item.get("isCommonShare") is not True:
                raise DataError("모의 호가는 KOSPI·KOSDAQ 보통주를 지원합니다.")
            self._instruments[symbol] = (now, instrument)
        else:
            instrument = cached[1]
        result, _ = self.client.get(
            "/api/v1/orderbook", {"symbol": symbol}, group="market-data", stop=stop
        )
        payload = json_object(result)
        if payload.get("currency") != "KRW":
            raise DataError("원화 주식 호가만 모의 계좌에서 사용할 수 있습니다.")
        ask, ask_size = best_level(payload.get("asks"), ask=True)
        bid, bid_size = best_level(payload.get("bids"), ask=False)
        return PaperQuote(
            symbol,
            instant(payload.get("timestamp")),
            bid,
            ask,
            bid_size,
            ask_size,
            instrument.status,
        )
