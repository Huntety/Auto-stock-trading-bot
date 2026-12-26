import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from math import isfinite
from pathlib import Path
from typing import cast

from trading_system.application.features import INVESTORS, MACRO_SERIES
from trading_system.data.krx_universe import TRADES, krx_trade, parsed_rows
from trading_system.data.public_data_http import PublicDataset
from trading_system.data.public_universe import (
    CACHE,
    cached_rows,
    price_cache_path,
    public_turnover,
)
from trading_system.data.repository import ParquetRepository
from trading_system.data.types import DataError, DataSet, kr_symbol
from trading_system.data.universe_files import csv_rows
from trading_system.domain.market import DailyBar, Instrument, Market, TradingStatus
from trading_system.domain.research import TimedValue


def read_bars(
    repo: ParquetRepository, dataset: DataSet, instrument: Instrument
) -> dict[date, DailyBar]:
    prices: dict[date, DailyBar] = {}
    for row in repo.preview(dataset, instrument.symbol, limit=10000):
        session = cast(date, row["session"])
        prices[session] = DailyBar(
            instrument,
            session,
            cast(datetime, row["available_at"]),
            cast(datetime, row["collected_at"]),
            str(row["source"]),
            cast(Decimal, row["open"]),
            cast(Decimal, row["high"]),
            cast(Decimal, row["low"]),
            cast(Decimal, row["close"]),
            cast(int, row["volume"]),
        )
    return prices


def instrument_for(repo: ParquetRepository, symbol: str) -> Instrument:
    profiles = repo.preview(DataSet.DETAILS, symbol, limit=1)
    if not profiles:
        raise DataError(f"{symbol}의 종목 기준정보가 없습니다. 데이터 관리에서 먼저 수집하세요.")
    row = profiles[0]
    return Instrument(
        symbol, Market(str(row["market"])), str(row["name"]), TradingStatus(str(row["status"]))
    )


def read_flows(repo: ParquetRepository, symbol: str) -> dict[str, dict[date, TimedValue]]:
    flows: dict[str, dict[date, TimedValue]] = {investor: {} for investor in INVESTORS}
    for row in repo.preview(DataSet.FLOW, symbol, limit=10000):
        day = cast(date, row["session"])
        available = max(cast(datetime, row["available_at"]), cast(datetime, row["collected_at"]))
        for investor in INVESTORS:
            value = row[f"{investor}_netBuyVolume"]
            if value is not None:
                flows[investor][day] = TimedValue(day, available, float(cast(int, value)))
    return flows


def read_turnover(
    root: Path, sessions: Iterable[date], symbols: Mapping[Market, set[str]]
) -> dict[str, dict[date, TimedValue]]:
    data: dict[str, dict[date, TimedValue]] = defaultdict(dict)
    for day in sessions:
        for market, codes in symbols.items():
            path = root / "universe/krx-cache" / TRADES[market] / f"{day.isoformat()}.json"
            if not path.exists():
                continue
            try:
                available = datetime.fromtimestamp(path.stat().st_mtime, UTC)
                downloaded = parsed_rows(json.loads(path.read_text(encoding="utf-8")))
                for row in downloaded:
                    if row.get("ISU_CD") not in codes:
                        continue
                    value = krx_trade(market, day, row)
                    if value.won is not None:
                        data[value.symbol][day] = TimedValue(day, available, float(value.won))
            except (OSError, ValueError, KeyError) as error:
                raise DataError(
                    f"KRX 거래대금 캐시를 읽을 수 없습니다. {market.value} {day}"
                ) from error
        path = price_cache_path(root / "universe" / CACHE, day)
        if path.is_file():
            available = datetime.fromtimestamp(path.stat().st_mtime, UTC)
            rows = cached_rows(path, day, PublicDataset.PRICES)
            for value in public_turnover(rows, day):
                if value.symbol not in symbols.get(value.market, set()) or value.won is None:
                    continue
                original = data[value.symbol].get(day)
                if original is None or original.available_at > available:
                    data[value.symbol][day] = TimedValue(day, available, float(value.won))
    return dict(data)


def point_in_time(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("available_at requires an offset")
    return stamp


def read_macro(path: Path) -> dict[str, list[TimedValue]]:
    if not path.exists():
        return {}
    rows = csv_rows(path.read_bytes(), {"series", "session", "available_at", "value"}, "macro.csv")
    result: dict[str, list[TimedValue]] = defaultdict(list)
    try:
        for row in rows:
            series = row["series"]
            number = float(row["value"])
            if series not in MACRO_SERIES or not isfinite(number):
                raise ValueError("unknown series or nonfinite value")
            result[series].append(
                TimedValue(
                    date.fromisoformat(row["session"]), point_in_time(row["available_at"]), number
                )
            )
    except ValueError as error:
        raise DataError("macro.csv 지표, 날짜, 값 또는 공개 시각이 잘못되었습니다.") from error
    return dict(result)


def read_sectors(
    path: Path, dates: Sequence[date], cutoffs: Mapping[date, datetime]
) -> dict[date, dict[str, str]]:
    if not path.exists():
        return {}
    rows = csv_rows(
        path.read_bytes(), {"symbol", "sector", "effective_on", "available_at"}, "sectors.csv"
    )
    records: list[tuple[date, datetime, str, str]] = []
    try:
        for row in rows:
            records.append(
                (
                    date.fromisoformat(row["effective_on"]),
                    point_in_time(row["available_at"]),
                    kr_symbol(row["symbol"]),
                    row["sector"],
                )
            )
    except ValueError as error:
        raise DataError("sectors.csv의 기준일 또는 공개 시각이 잘못되었습니다.") from error
    ordered = sorted(records)
    return {
        day: {
            symbol: sector
            for effective, available, symbol, sector in ordered
            if effective <= day and available <= cutoffs[day]
        }
        for day in dates
    }
