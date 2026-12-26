from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from threading import Event
from urllib.parse import quote

from trading_system.data.toss_http import TossClient, json_object
from trading_system.data.toss_provider import decimal, objects, stock_details, text
from trading_system.data.types import KST, DataError
from trading_system.domain.live import LiveAccount, LiveHolding, LiveOrder, LiveSnapshot
from trading_system.domain.market import TradingStatus
from trading_system.domain.trading import OrderRequest, Side


def order_time(value: object) -> datetime:
    stamp = text(value)
    try:
        parsed = datetime.fromisoformat(stamp)
    except ValueError:
        try:
            return datetime.strptime(stamp, "%m/%d/%Y %H:%M:%S").replace(tzinfo=KST)
        except ValueError as error:
            raise DataError("주문 시각 형식이 올바르지 않습니다.") from error
    if parsed.utcoffset() is None:
        raise DataError("주문 시각에 시간대가 없습니다.")
    return parsed


def native_order(item: dict[str, object]) -> LiveOrder:
    raw_price = item.get("price")
    quantity = decimal(item.get("quantity"))
    filled = decimal(json_object(item.get("execution")).get("filledQuantity"))
    if not 0 <= filled <= quantity:
        raise DataError("주문 수량과 체결량을 확인하세요.")
    return LiveOrder(
        text(item.get("orderId")),
        text(item.get("symbol")),
        text(item.get("side")),
        decimal(raw_price) if raw_price is not None else None,
        quantity,
        filled,
        text(item.get("status")),
        order_time(item.get("orderedAt")),
    )


class TossLiveAPI:
    def __init__(self, client: TossClient) -> None:
        self.client = client

    def accounts(self) -> tuple[LiveAccount, ...]:
        raw, _ = self.client.get("/api/v1/accounts", {}, group="account", stop=Event())
        result = []
        for item in objects(raw):
            if item.get("accountType") != "BROKERAGE":
                continue
            seq = item.get("accountSeq")
            if type(seq) is not int or seq <= 0:
                raise DataError("계좌 순번 형식이 올바르지 않습니다.")
            number = text(item.get("accountNo"))
            fingerprint = sha256(number.encode()).hexdigest()
            if len(number) < 5:
                raise DataError("증권 계좌 번호 형식이 올바르지 않습니다.")
            result.append(LiveAccount(seq, fingerprint, f"종합매매 · 끝 {number[-4:]}"))
        return tuple(result)

    def _get(self, account: LiveAccount, path: str, params: dict[str, str | int]) -> object:
        result, _ = self.client.get(
            path, params, group="account", stop=Event(), account_seq=account.sequence
        )
        return result

    def buying_power(self, account: LiveAccount) -> Decimal:
        raw = json_object(self._get(account, "/api/v1/buying-power", {"currency": "KRW"}))
        if raw.get("currency") != "KRW":
            raise DataError("원화 매수 가능 금액을 확인할 수 없습니다.")
        return decimal(raw.get("cashBuyingPower"))

    def sellable(self, account: LiveAccount, symbol: str) -> Decimal:
        raw = json_object(self._get(account, "/api/v1/sellable-quantity", {"symbol": symbol}))
        return decimal(raw.get("sellableQuantity"))

    def holdings(self, account: LiveAccount) -> tuple[Decimal, tuple[LiveHolding, ...]]:
        raw = json_object(self._get(account, "/api/v1/holdings", {}))
        total = decimal(json_object(json_object(raw.get("marketValue")).get("amount")).get("krw"))
        rows = tuple(
            LiveHolding(
                text(row.get("symbol")),
                text(row.get("name")),
                decimal(row.get("quantity")),
                decimal(row.get("averagePurchasePrice")),
                decimal(row.get("lastPrice")),
            )
            for row in objects(raw.get("items"))
            if row.get("currency") == "KRW"
        )
        return total, rows

    def orders(self, account: LiveAccount, *, open_only: bool) -> tuple[LiveOrder, ...]:
        params: dict[str, str | int] = (
            {"status": "OPEN"}
            if open_only
            else {
                "status": "CLOSED",
                "limit": 50,
            }
        )
        raw = json_object(self._get(account, "/api/v1/orders", params))
        return tuple(
            native_order(row) for row in objects(raw.get("orders")) if row.get("currency") == "KRW"
        )

    def snapshot(self, account: LiveAccount) -> LiveSnapshot:
        power = self.buying_power(account)
        value, holdings = self.holdings(account)
        return LiveSnapshot(
            power,
            value,
            holdings,
            self.orders(account, open_only=True),
            self.orders(account, open_only=False),
            datetime.now(UTC),
        )

    def order(self, account: LiveAccount, broker_id: str) -> LiveOrder:
        raw = json_object(self._get(account, f"/api/v1/orders/{quote(broker_id, safe='')}", {}))
        if raw.get("currency") != "KRW":
            raise DataError("원화 국내 주문만 지원합니다.")
        order = native_order(raw)
        if order.broker_id != broker_id:
            raise DataError("조회 주문의 식별자가 요청과 일치하지 않습니다.")
        return order

    def require_common_share(self, symbol: str) -> None:
        raw, _ = self.client.get("/api/v1/stocks", {"symbols": symbol}, group="stock", stop=Event())
        row = next((item for item in objects(raw) if item.get("symbol") == symbol), None)
        if row is None or row.get("isCommonShare") is not True:
            raise DataError("KOSPI·KOSDAQ 보통주 종목 정보를 확인하세요.")
        if stock_details(row).status is not TradingStatus.ACTIVE:
            raise DataError("거래 가능한 종목이 아닙니다.")

    def submit(self, account: LiveAccount, order: OrderRequest) -> str:
        if order.limit_price is None or order.side not in (Side.BUY, Side.SELL):
            raise DataError("실전 어댑터는 원화 지정가 주문을 지원합니다.")
        payload = {
            "clientOrderId": order.client_order_id,
            "symbol": order.symbol,
            "side": order.side.value,
            "orderType": "LIMIT",
            "timeInForce": "DAY",
            "quantity": str(order.quantity),
            "price": format(order.limit_price, "f"),
        }
        response = json_object(
            self.client.post_once(
                "/api/v1/orders",
                payload,
                account_seq=account.sequence,
                stop=Event(),
            )
        )
        if response.get("clientOrderId") != order.client_order_id:
            raise DataError("응답의 고객 주문 ID를 확인할 수 없습니다.")
        return text(response.get("orderId"))

    def cancel(self, account: LiveAccount, broker_id: str) -> str:
        response = self.client.post_once(
            f"/api/v1/orders/{quote(broker_id, safe='')}/cancel",
            {},
            account_seq=account.sequence,
            stop=Event(),
        )
        return text(json_object(response).get("orderId"))
