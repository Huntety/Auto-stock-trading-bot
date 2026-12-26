import json
from datetime import date
from pathlib import Path
from threading import Event

import pytest

from trading_system.application.monthly_universe import MonthlyUniverse
from trading_system.data.public_data_http import PublicDataClient, PublicDataset, Rows, page_rows
from trading_system.data.public_universe import CACHE, PublicUniverseLoader
from trading_system.data.research_inputs import read_turnover
from trading_system.data.types import DataError
from trading_system.domain.market import Market
from trading_system.domain.universe import UniversePolicy, UniverseReason

MONTH = date(2025, 12, 1)
CUTOFF = date(2025, 11, 28)
PREVIOUS = date(2025, 11, 27)


def page(number: int, items: object, total: int) -> bytes:
    return json.dumps(
        {
            "response": {
                "header": {"resultCode": "00"},
                "body": {"pageNo": number, "totalCount": total, "items": items},
            }
        }
    ).encode()


def test_portal_has_paginated_rows_and_sanitizes_auth_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = {"basDt": "20251128", "trPrc": "3400"}
    second = {"basDt": "20251128", "trPrc": "4500"}
    client = PublicDataClient("local-credential")
    responses = {
        1: page(1, {"item": [first]}, 2),
        2: page(2, {"item": second}, 2),
    }

    def transport(dataset: PublicDataset, day: date, number: int, stop: Event) -> bytes:
        assert dataset is PublicDataset.PRICES
        assert day == CUTOFF
        assert not stop.is_set()
        return responses[number]

    monkeypatch.setattr(client, "_get", transport)
    assert client.rows(PublicDataset.PRICES, CUTOFF, Event()) == [first, second]
    responses[2] = page(2, {"item": second}, 3)
    with pytest.raises(DataError, match="건수가 일치하지 않습니다"):
        client.rows(PublicDataset.PRICES, CUTOFF, Event())
    assert page_rows(page(1, "", 0), PublicDataset.PRICES, 1) == ([], 0)
    with pytest.raises(DataError, match=r"인증 오류 \(30\)"):
        page_rows(
            b"<OpenAPI_ServiceResponse><cmmMsgHeader><returnReasonCode>30</returnReasonCode>"
            b"</cmmMsgHeader></OpenAPI_ServiceResponse>",
            PublicDataset.PRICES,
            1,
        )


@pytest.mark.parametrize("missing_metadata", (False, True))
def test_verified_month_needs_explicit_status_and_cutoff_metadata(
    tmp_path: Path, missing_metadata: bool
) -> None:
    securities = (
        ("KOSPI", "005930", "KR7005930003", "Example", 9000),
        ("KOSPI", "005935", "KR7005931001", "Example Preferred", 15000),
        ("KOSDAQ", "000010", "KR7000010001", "Second", 7000),
        ("KOSDAQ", "000020", "KR7000020001", "Restricted", 20000),
    )

    def request(dataset: PublicDataset, day: date, stop: Event) -> Rows:
        assert day in (CUTOFF, PREVIOUS)
        stamp = day.strftime("%Y%m%d")
        if dataset is PublicDataset.PRICES:
            return [
                {"basDt": stamp, "mrktCtg": market, "srtnCd": code, "trPrc": amount}
                for market, code, _isin, _name, amount in securities
            ]
        if dataset is PublicDataset.LISTINGS:
            return [
                {
                    "basDt": stamp,
                    "mrktCtg": market,
                    "srtnCd": f"A{code}",
                    "isinCd": isin,
                    "itmsNm": name,
                }
                for market, code, isin, name, _amount in securities
            ]
        return [
            {
                "basDt": stamp,
                "isinCd": isin,
                "scrsItmsKcdNm": "우선주" if code == "005935" else "보통주",
                "lstgDt": "20200102",
                "lstgAbolDt": None,
            }
            for _market, code, isin, _name, _amount in securities
            if not missing_metadata or code != "000020"
        ]

    policy = UniversePolicy(1, 1, 2, 2)
    cache = tmp_path / "universe" / CACHE
    loader = PublicUniverseLoader(request, cache, policy)
    workbook = MonthlyUniverse(policy)
    status_bytes = (
        b"as_of,market,symbol,status\n"
        b"2025-11-28,KOSPI,005930,ACTIVE\n"
        b"2025-11-28,KOSDAQ,000010,ACTIVE\n"
        b"2025-11-28,KOSDAQ,000020,SUSPENDED\n"
    )
    preview = loader.load(MONTH, Event(), None, lambda *_: None)
    assert workbook.build(MONTH, preview, allow_unverified=True).preliminary

    def offline(dataset: PublicDataset, day: date, stop: Event) -> Rows:
        raise AssertionError("Cached observations should be reused")

    loader = PublicUniverseLoader(offline, cache, policy)
    inputs = loader.load(MONTH, Event(), status_bytes, lambda *_: None)
    result = workbook.build(MONTH, inputs, allow_unverified=True)
    assert result.cutoff == CUTOFF
    assert result.preliminary is missing_metadata
    included = {row.symbol for row in result.rows if row.included}
    assert included == {"005930", "000010"}
    reasons = {row.symbol: row.reason for row in result.rows}
    assert reasons["005935"] is UniverseReason.SECURITY
    restricted = UniverseReason.MISSING_LISTING if missing_metadata else UniverseReason.SUSPENDED
    assert reasons["000020"] is restricted
    observations = read_turnover(
        tmp_path, iter((PREVIOUS, CUTOFF)), {Market.KOSPI: {"005930"}, Market.KOSDAQ: {"000010"}}
    )
    assert observations["005930"][CUTOFF].value == 9000
    assert observations["000010"][PREVIOUS].value == 7000
