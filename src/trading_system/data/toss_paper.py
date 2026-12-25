from threading import Event
from time import monotonic

from trading_system.data.toss_http import TossClient, json_object
from trading_system.data.toss_provider import instant, integer, objects, stock_details
from trading_system.data.types import DataError, kr_symbol
from trading_system.domain.market import Instrument
from trading_system.domain.paper import PaperQuote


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
