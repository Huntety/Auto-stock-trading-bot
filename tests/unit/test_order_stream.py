from collections.abc import Iterator
from contextlib import contextmanager
from time import monotonic, sleep

import pytest

from trading_system.data.toss_http import TossClient, TossCredentials
from trading_system.data.toss_order_stream import OrderStream


def test_stream_redeclares_subscription_after_connection_dropout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payloads: list[str] = []
    connections: list[bool] = []

    class Socket:
        def __init__(self, fail: bool) -> None:
            self.fail = fail
            self.first = True

        def send(self, frame: str) -> None:
            payloads.append(frame)

        def recv(self, timeout: float) -> str:
            if self.first:
                self.first = False
                return '{"type":"subscriptions","subscribed":["personal:order:3"]}'
            if self.fail:
                raise OSError("fixture dropped connection")
            sleep(0.05)
            raise TimeoutError

    @contextmanager
    def connect(url: str, **options: object) -> Iterator[Socket]:
        assert url == "wss://openapi-ws.tossinvest.com/ws/v1"
        assert options["additional_headers"] == {"Authorization": "Bearer fixture"}
        first = not connections
        connections.append(first)
        yield Socket(first)

    monkeypatch.setattr("trading_system.data.toss_order_stream.connect", connect)
    monkeypatch.setattr(TossClient, "bearer_token", lambda self, stop: "fixture")
    stream = OrderStream(TossClient(TossCredentials("test", "test")), 3)
    try:
        end = monotonic() + 5
        while monotonic() < end:
            update = stream.observe()
            if update.revision >= 2:
                break
            sleep(0.03)
        assert stream.observe().revision == 2
        assert len(payloads) == 2 and payloads[0] == payloads[1]
        assert '"personal:order"' in payloads[0] and '"3"' in payloads[0]
    finally:
        stream.close()
