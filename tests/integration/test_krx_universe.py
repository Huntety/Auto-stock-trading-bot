from datetime import date
from io import BytesIO
from pathlib import Path
from threading import Event
from zipfile import ZipFile

import pytest

from trading_system.application.monthly_universe import MonthlyUniverse
from trading_system.data.krx_universe import MASTER, TRADES, KrxUniverseLoader
from trading_system.data.types import DataError
from trading_system.data.universe_files import UniverseStore, read_bundle
from trading_system.domain.market import Market, TradingStatus
from trading_system.domain.universe import UniversePolicy, UniverseReason

MONTH = date(2026, 12, 1)
CUTOFF = date(2026, 11, 30)


def test_krx_fields_status_and_cached_cutoff(tmp_path: Path) -> None:
    calls: list[tuple[str, date]] = []

    def fixture(api: str, day: date, _stop: Event) -> list[dict[str, str]]:
        calls.append((api, day))
        assert day < MONTH
        market = next(market for market in Market if api in (MASTER[market], TRADES[market]))
        code = "005930" if market is Market.KOSPI else "000010"
        if api == TRADES[market]:
            return [
                {
                    "ISU_CD": code,
                    "MKT_NM": market.value,
                    "BAS_DD": f"{day:%Y%m%d}",
                    "ACC_TRDVAL": "1,250",
                }
            ]
        return [
            {
                "ISU_SRT_CD": code,
                "ISU_NM": "Fixture",
                "LIST_DD": "20200102",
                "MKT_TP_NM": market.value,
                "SECUGRP_NM": "주권",
                "SECT_TP_NM": "-",
                "KIND_STKCERT_TP_NM": "보통주",
            }
        ]

    risk = (
        b"as_of,market,symbol,status\n2026-11-30,KOSPI,005930,WATCHLIST\n"
        b"2026-11-30,KOSDAQ,000010,ACTIVE\n"
    )
    policy = UniversePolicy(200, 100, 2, 2)
    loader = KrxUniverseLoader(fixture, tmp_path / "cache", policy)
    first = loader.load(MONTH, Event(), risk, lambda done, total, day: None)
    assert first.cutoff == CUTOFF and len(calls) == 6
    result = MonthlyUniverse(policy).build(MONTH, first)
    assert [row.reason for row in result.rows] == [
        UniverseReason.SELECTED,
        UniverseReason.WATCHLIST,
    ]
    assert result.rows[0].twice_median_won == 2500
    assert not result.preliminary
    assert loader.load(MONTH, Event(), risk, lambda done, total, day: None) == first
    assert len(calls) == 6


def fixture_zip(as_of: str = "2026-11-30") -> bytes:
    target = BytesIO()
    with ZipFile(target, "w") as archive:
        archive.writestr("sessions.csv", "session\n2026-11-27\n2026-11-30\n")
        archive.writestr(
            "listings.csv",
            "as_of,market,symbol,name,listed_at,security,status\n"
            f"{as_of},KOSPI,000010,Alpha,2021-01-01,보통주,ACTIVE\n"
            f"{as_of},KOSDAQ,000020,Beta,2021-01-01,보통주,ACTIVE\n",
        )
        archive.writestr(
            "turnover.csv",
            "session,market,symbol,turnover_krw\n"
            "2026-11-27,KOSPI,000010,110\n2026-11-30,KOSPI,000010,111\n"
            "2026-11-27,KOSDAQ,000020,210\n2026-11-30,KOSDAQ,000020,211\n",
        )
    return target.getvalue()


def test_monthly_bundle_round_trip(tmp_path: Path) -> None:
    inputs = read_bundle(fixture_zip())
    result = MonthlyUniverse(UniversePolicy(1, 1, 2, 2)).build(MONTH, inputs)
    store = UniverseStore(tmp_path)
    store.save(result)
    assert store.load(MONTH) == result
    assert store.months() == (MONTH,)
    assert result.rows[0].status is TradingStatus.ACTIVE


def test_future_listing_snapshot_is_rejected() -> None:
    inputs = read_bundle(fixture_zip("2026-12-01"))
    with pytest.raises(DataError, match="직전 달"):
        MonthlyUniverse(UniversePolicy(1, 1, 2, 2)).build(MONTH, inputs)
