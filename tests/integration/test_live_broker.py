import json
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from itertools import count
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from trading_system.application.live_broker import TossBroker
from trading_system.data.toss_http import HttpResponse, TossClient, TossCredentials
from trading_system.data.toss_live import TossLiveAPI
from trading_system.data.toss_order_stream import classify_frame
from trading_system.data.types import KST
from trading_system.domain.live import DispatchStatus, LiveApproval, LiveError
from trading_system.domain.trading import OrderRequest, Side
from trading_system.infrastructure.live_store import LiveStore

WHEN = datetime(2026, 7, 20, 1, tzinfo=UTC)
SESSION = WHEN.astimezone(KST).date()


class Exchange:
    def __init__(self) -> None:
        self.writes: list[tuple[str, object]] = []
        self.create_status = 200
        self.order_snapshot: dict[str, object] = {
            "orderId": "broker-id",
            "symbol": "005930",
            "side": "BUY",
            "price": "70000",
            "quantity": "2",
            "currency": "KRW",
            "orderedAt": "2026-07-20T10:00:00+09:00",
            "status": "PENDING",
            "execution": {"filledQuantity": "0"},
        }

    def __call__(
        self, method: str, target: str, headers: dict[str, str], body: bytes | None
    ) -> HttpResponse:
        route = urlsplit(target)
        path = route.path
        if path == "/oauth2/token":
            assert method == "POST"
            return HttpResponse(200, {}, b'{"access_token":"test-value","expires_in":3600}')
        assert headers["Authorization"] == "Bearer test-value"
        if path == "/api/v1/accounts":
            assert "X-Tossinvest-Account" not in headers
            return self.reply(
                [{"accountSeq": 3, "accountNo": "12345678901", "accountType": "BROKERAGE"}]
            )
        if path == "/api/v1/stocks":
            return self.reply(
                [
                    {
                        "symbol": "005930",
                        "name": "삼성전자",
                        "market": "KOSPI",
                        "status": "ACTIVE",
                        "currency": "KRW",
                        "isCommonShare": True,
                    }
                ]
            )
        assert headers["X-Tossinvest-Account"] == "3"
        if path == "/api/v1/buying-power":
            return self.reply({"currency": "KRW", "cashBuyingPower": "1000000"})
        if path == "/api/v1/sellable-quantity":
            return self.reply({"sellableQuantity": "2"})
        if path == "/api/v1/holdings":
            return self.reply({"items": [], "marketValue": {"amount": {"krw": "0"}}})
        if method == "GET":
            if path == "/api/v1/orders":
                return self.reply(
                    {
                        "orders": [self.order_snapshot] if route.query == "status=OPEN" else [],
                        "nextCursor": None,
                        "hasNext": False,
                    }
                )
            assert path == "/api/v1/orders/broker-id"
            return self.reply(self.order_snapshot)
        assert method == "POST" and body is not None
        decoded = json.loads(body)
        self.writes.append((path, decoded))
        if path.endswith("/cancel"):
            return self.reply({"orderId": "cancel-id"})
        if self.create_status == 0:
            raise TimeoutError("fixture exchange response lost")
        if self.create_status != 200:
            return HttpResponse(self.create_status, {}, b"{}")
        return self.reply({"orderId": "broker-id", "clientOrderId": decoded["clientOrderId"]})

    @staticmethod
    def reply(result: object) -> HttpResponse:
        return HttpResponse(200, {}, json.dumps({"result": result}).encode())


def setup(tmp_path: Path) -> tuple[Exchange, TossLiveAPI, LiveStore]:
    exchange = Exchange()
    clock = count()
    api = TossLiveAPI(
        TossClient(
            TossCredentials("test-client", "test-secret"),
            exchange,
            clock=lambda: float(next(clock)),
        )
    )
    return exchange, api, LiveStore(tmp_path / "live/state.sqlite3")


def request(key: str, quantity: int = 2) -> OrderRequest:
    return OrderRequest(key, "005930", Side.BUY, quantity, SESSION, Decimal(70_000))


def test_live_reads_and_missing_approval_cannot_send(tmp_path: Path) -> None:
    exchange, api, store = setup(tmp_path)
    (account,) = api.accounts()
    assert account.label.endswith("8901") and "123456" not in repr(account)
    broker = TossBroker(api, store, account, clock=lambda: WHEN)
    snapshot = broker.snapshot()
    assert snapshot.buying_power == Decimal(1_000_000)
    assert snapshot.open_orders[0].broker_id == "broker-id"
    assert snapshot.open_orders[0].filled == 0
    with pytest.raises(LiveError, match="별도 승인"):
        broker.submit(request("req-locked"))
    assert not exchange.writes


def test_acknowledgment_deduplication_and_cancel_during_stop(tmp_path: Path) -> None:
    exchange, api, store = setup(tmp_path)
    (account,) = api.accounts()
    approval = LiveApproval(account.fingerprint, SESSION, 200_000, 200_000, 100_000, 1_000_000)
    broker = TossBroker(api, store, account, approval=approval, clock=lambda: WHEN)
    submitted = broker.submit(request("req-1"))
    assert submitted.status is DispatchStatus.ACKNOWLEDGED
    assert broker.submit(request("req-1")) == submitted
    with pytest.raises(LiveError, match="일일 매수"):
        broker.submit(request("req-cap"))
    store.stop()
    with pytest.raises(LiveError, match="비상"):
        broker.submit(request("req-halt"))
    cancellation = broker.cancel("broker-id")
    assert cancellation.broker_id == "cancel-id"
    assert broker.cancel("broker-id") == cancellation
    assert store.stopped()
    first = api.snapshot(account)
    finished = replace(first.open_orders[0], status="FILLED", filled=Decimal(2))
    store.reconcile(account.fingerprint, replace(first, recent_orders=(finished,)))
    store.reconcile(account.fingerprint, first)
    saved = {row.key: row for row in LiveStore(store.path).list(account.fingerprint)}
    assert saved["req-1"].observed_status == "FILLED"
    assert saved["req-1"].observed_filled == "2"
    assert exchange.writes == [
        (
            "/api/v1/orders",
            {
                "clientOrderId": "req-1",
                "symbol": "005930",
                "side": "BUY",
                "orderType": "LIMIT",
                "timeInForce": "DAY",
                "price": "70000",
                "quantity": "2",
            },
        ),
        ("/api/v1/orders/broker-id/cancel", {}),
    ]


@pytest.mark.parametrize("status", [0, 409, 500, 429])
def test_ambiguous_or_limited_dispatch_is_never_automatically_replayed(
    tmp_path: Path,
    status: int,
) -> None:
    exchange, api, store = setup(tmp_path)
    exchange.create_status = status
    (account,) = api.accounts()
    approval = LiveApproval(account.fingerprint, SESSION, 500_000, 500_000, 100_000, 1_000_000)
    broker = TossBroker(api, store, account, approval=approval, clock=lambda: WHEN)
    first = broker.submit(request("req-lost"))
    expected = DispatchStatus.REJECTED if status == 429 else DispatchStatus.UNKNOWN
    assert first.status is expected
    reopened = TossBroker(
        api, LiveStore(store.path), account, approval=approval, clock=lambda: WHEN
    )
    assert reopened.submit(request("req-lost")) == first
    assert api.snapshot(account).buying_power > 0
    if expected is DispatchStatus.UNKNOWN:
        with pytest.raises(LiveError, match="불명확한 주문"):
            reopened.submit(request("req-duplicate"))
    assert len(exchange.writes) == 1


def test_order_frames_are_account_scoped_and_acknowledged() -> None:
    assert (
        classify_frame('{"type":"subscriptions","subscribed":["personal:order:3"]}', 3) == "ready"
    )
    assert classify_frame('{"type":"subscriptions","subscribed":[]}', 3) == "denied"
    frame = json.dumps(
        {
            "type": "message",
            "topic": "personal:order:3",
            "data": {"accountSeq": "3", "order": {"orderId": "broker-id"}},
        }
    )
    assert classify_frame(frame, 3) == "order"
    assert classify_frame(frame, 4) == "ignore"
    assert classify_frame('{"type":"error","error":{"code":"auth-revoked"}}', 3) == "renew"
