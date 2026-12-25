import json
from urllib.parse import urlsplit

from trading_system.data.toss_http import HttpResponse, TossClient, TossCredentials
from trading_system.data.toss_paper import TossPaperFeed
from trading_system.domain.market import TradingStatus


def test_paper_feed_uses_only_token_stock_reference_and_orderbook() -> None:
    calls: list[tuple[str, str]] = []

    def request(
        method: str, target: str, headers: dict[str, str], body: bytes | None
    ) -> HttpResponse:
        path = urlsplit(target).path
        calls.append((method, path))
        if path == "/oauth2/token":
            value: object = {"access_token": "fixture", "expires_in": 3600}
        else:
            assert headers["Authorization"] == "Bearer fixture"
            if path == "/api/v1/stocks":
                value = {
                    "result": [
                        {
                            "symbol": "005930",
                            "name": "삼성전자",
                            "market": "KOSPI",
                            "isCommonShare": True,
                            "currency": "KRW",
                            "status": "ACTIVE",
                        }
                    ]
                }
            else:
                assert path == "/api/v1/orderbook"
                value = {
                    "result": {
                        "timestamp": "2026-07-20T09:30:00.123+09:00",
                        "currency": "KRW",
                        "asks": [
                            {"price": "73300", "volume": "15"},
                            {"price": "73200", "volume": "9"},
                        ],
                        "bids": [
                            {"price": "73100", "volume": "8"},
                            {"price": "73000", "volume": "24"},
                        ],
                    }
                }
        return HttpResponse(200, {}, json.dumps(value).encode())

    feed = TossPaperFeed(TossClient(TossCredentials("id", "secret"), request))
    result = feed.quote("005930")
    assert (result.bid, result.ask, result.bid_size, result.ask_size) == (73100, 73200, 8, 9)
    assert result.status is TradingStatus.ACTIVE
    assert calls == [
        ("POST", "/oauth2/token"),
        ("GET", "/api/v1/stocks"),
        ("GET", "/api/v1/orderbook"),
    ]
