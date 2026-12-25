import gzip
import json
from datetime import date
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from urllib.parse import parse_qs, urlsplit

import pytest

from trading_system.application.collection import CollectionRequest, CollectionStatus, Collector
from trading_system.data.repository import ParquetRepository
from trading_system.data.toss_http import HttpResponse, TossClient, TossCredentials, TossHttpError
from trading_system.data.toss_provider import TossDataProvider
from trading_system.data.types import DataError, DataSet, DateSpan
from trading_system.domain.market import Market

SYMBOL = "DEMO01"
CREDENTIALS = TossCredentials("fixture-id", "fixture-secret")
SPAN = DateSpan(date(2024, 1, 2), date(2024, 1, 4))


def response(body: object, status: int = 200) -> HttpResponse:
    return HttpResponse(status, {}, json.dumps(body).encode())


def candle(day: int) -> dict[str, str]:
    return {
        "timestamp": f"2024-01-{day:02d}T00:00:00+09:00",
        "openPrice": "99",
        "highPrice": "101.2",
        "lowPrice": "98",
        "closePrice": "100",
        "volume": "5000",
        "currency": "KRW",
    }


class DocumentedFixture:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(
        self, method: str, target: str, headers: dict[str, str], body: bytes | None
    ) -> HttpResponse:
        self.calls.append(target)
        path = urlsplit(target).path
        if path == "/oauth2/token":
            assert method == "POST"
            assert body is not None
            assert parse_qs(body.decode()) == {
                "grant_type": ["client_credentials"],
                "client_id": ["fixture-id"],
                "client_secret": ["fixture-secret"],
            }
            return response({"access_token": "unpublished-fixture-token", "expires_in": 3600})

        assert method == "GET" and headers["Authorization"] == "Bearer unpublished-fixture-token"
        if path == "/api/v1/stocks":
            return response(
                {
                    "result": [
                        {
                            "symbol": SYMBOL,
                            "name": "예시 종목",
                            "market": "KOSPI",
                            "securityType": "STOCK",
                            "currency": "KRW",
                            "status": "ACTIVE",
                            "isCommonShare": True,
                            "sharesOutstanding": "10000",
                            "listDate": "2020-01-02",
                            "koreanMarketDetail": {
                                "krxTradingSuspended": False,
                                "liquidationTrading": False,
                            },
                        }
                    ]
                }
            )
        if path == "/api/v1/stocks/all":
            assert parse_qs(urlsplit(target).query) == {
                "market": ["KOSPI"],
                "status": ["ACTIVE"],
                "securityType": ["STOCK"],
                "commonShare": ["true"],
            }
            return response(
                {
                    "result": [
                        {
                            "symbol": SYMBOL,
                            "name": "예시 종목",
                            "securityType": "STOCK",
                            "isCommonShare": True,
                            "isinCode": "TEST-VALUE",
                        }
                    ]
                }
            )
        if path == "/api/v1/candles":
            query = parse_qs(urlsplit(target).query)
            assert "%2B09%3A00" in target
            assert query["interval"] == ["1d"] and query["count"] == ["200"]
            assert query["adjusted"][0] in ("true", "false")
            if query["before"] == ["2024-01-03T00:00:00+09:00"]:
                return response({"result": {"candles": [candle(3), candle(2)], "nextBefore": None}})
            return response(
                {
                    "result": {
                        "candles": [candle(4), candle(3)],
                        "nextBefore": "2024-01-03T00:00:00+09:00",
                    }
                }
            )
        if path == f"/api/v1/stocks/{SYMBOL}/investor-trading":
            return response(
                {
                    "result": {
                        "records": [
                            {
                                "date": "2024-01-03",
                                "updatedAt": "2024-01-04T08:00:00+09:00",
                                "individual": None,
                                "foreigner": {
                                    "buyVolume": "11",
                                    "sellVolume": "12",
                                    "netBuyVolume": "-1",
                                },
                            }
                        ],
                        "nextUntil": None,
                    }
                }
            )
        pytest.fail(f"unexpected request {target}")


def wait_job(collector: Collector) -> CollectionStatus:
    deadline = monotonic() + 10
    while collector.status().status is CollectionStatus.RUNNING:
        assert monotonic() < deadline
        sleep(0.02)
    return collector.status().status


def test_collection_reads_official_shapes_and_resumes_saved_ranges(tmp_path: Path) -> None:
    repo = ParquetRepository(tmp_path)
    transport = DocumentedFixture()
    collector = Collector(repo, transport)
    request = CollectionRequest((SYMBOL,), (DataSet.RAW_PRICE, DataSet.FLOW), SPAN, False)

    assert collector.start(CREDENTIALS, request=request)
    assert wait_job(collector) is CollectionStatus.DONE, collector.status().errors
    prices = repo.preview(DataSet.RAW_PRICE, SYMBOL)
    assert [str(row["session"]) for row in prices] == ["2024-01-04", "2024-01-03", "2024-01-02"]
    assert str(prices[0]["high"]).rstrip("0") == "101.2"
    assert repo.preview(DataSet.ADJUSTED_PRICE, SYMBOL) == []
    flow = repo.preview(DataSet.FLOW, SYMBOL)[0]
    assert flow["foreigner_netBuyVolume"] == -1
    assert flow["individual_netBuyVolume"] is None
    assert len(list((tmp_path / "raw").rglob("*.json"))) == 4
    assert all(
        "fixture-token" not in p.read_text(encoding="utf-8")
        for p in (tmp_path / "raw").rglob("*.json")
    )
    assert not repo.missing(DataSet.RAW_PRICE, SYMBOL, SPAN)

    calls = transport.calls.copy()
    assert collector.start(CREDENTIALS, request=request)
    assert wait_job(collector) is CollectionStatus.DONE
    assert transport.calls == calls


def test_market_list_is_cached_for_same_day(tmp_path: Path) -> None:
    repo = ParquetRepository(tmp_path)
    transport = DocumentedFixture()
    collector = Collector(repo, transport)
    for _ in range(2):
        assert collector.start(CREDENTIALS, market=Market.KOSPI)
        assert wait_job(collector) is CollectionStatus.DONE, collector.status().errors
    assert len(transport.calls) == 2
    assert repo.preview(DataSet.MASTER, "KOSPI")[0]["key"] == SYMBOL


def test_pagination_rejects_a_stalled_cursor(tmp_path: Path) -> None:
    fixture = DocumentedFixture()

    def stuck(
        method: str, target: str, headers: dict[str, str], body: bytes | None
    ) -> HttpResponse:
        if target.startswith("/api/v1/candles"):
            return response(
                {
                    "result": {
                        "candles": [candle(4)],
                        "nextBefore": "2024-01-03T00:00:00+09:00",
                    }
                }
            )
        return fixture(method, target, headers, body)

    store = ParquetRepository(tmp_path)
    provider = TossDataProvider(TossClient(CREDENTIALS, stuck), store.archive)
    stock, _ = provider.details(SYMBOL, Event())
    with pytest.raises(DataError, match="커서"):
        list(provider.fetch(stock, DataSet.RAW_PRICE, SPAN, Event()))


def test_forbidden_does_not_retry_or_expose_secret() -> None:
    calls: list[str] = []

    def denied(
        method: str, target: str, headers: dict[str, str], body: bytes | None
    ) -> HttpResponse:
        calls.append(target)
        return response({"error": "forbidden", "detail": "fixture-secret"}, status=403)

    client = TossClient(CREDENTIALS, denied)
    with pytest.raises(TossHttpError, match="허용 IP") as error:
        client.get("/api/v1/stocks", {"symbols": SYMBOL}, group="stock", stop=Event())
    assert calls == ["/oauth2/token"]
    assert "fixture-secret" not in str(error.value)


def test_gzip_response_and_documented_expired_token_are_supported() -> None:
    def zipped(payload: object, status: int = 200) -> HttpResponse:
        body = gzip.compress(json.dumps(payload).encode())
        return HttpResponse(status, {"content-encoding": "gzip"}, body)

    calls: list[tuple[str, str]] = []

    def transport(
        method: str, target: str, headers: dict[str, str], body: bytes | None
    ) -> HttpResponse:
        assert headers["Accept-Encoding"] == "gzip"
        calls.append((method, headers.get("Authorization", "")))
        if target == "/oauth2/token":
            token = "initial" if len(calls) == 1 else "replacement"
            return zipped({"access_token": token, "expires_in": 3600})
        if headers["Authorization"] == "Bearer initial":
            return zipped({"code": "expired-token"}, 401)
        return zipped({"result": [{"symbol": SYMBOL}]})

    client = TossClient(CREDENTIALS, transport)
    result, raw = client.get("/api/v1/stocks", {"symbols": SYMBOL}, group="stock", stop=Event())

    assert result == [{"symbol": SYMBOL}]
    assert json.loads(raw) == {"result": result}
    assert calls == [
        ("POST", ""),
        ("GET", "Bearer initial"),
        ("POST", ""),
        ("GET", "Bearer replacement"),
    ]


def test_sqlite_guard_and_interval_gaps(tmp_path: Path) -> None:
    repo = ParquetRepository(tmp_path)
    with (
        repo.collection_lock(),
        pytest.raises(DataError, match="잠금"),
        ParquetRepository(tmp_path).collection_lock(),
    ):
        pytest.fail("should not run under a competing collection lock")
    with repo.collection_lock():
        assert repo.missing(DataSet.RAW_PRICE, SYMBOL, SPAN) == [SPAN]
