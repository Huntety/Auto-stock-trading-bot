from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path

from trading_system.application.feature_panel import FeatureData, make_features
from trading_system.application.forward_labels import generate_labels
from trading_system.data.repository import ParquetRepository
from trading_system.data.research_inputs import (
    instrument_for,
    read_bars,
    read_flows,
    read_macro,
    read_sectors,
    read_turnover,
)
from trading_system.data.research_output import save_research
from trading_system.data.types import KST, DataError, DataSet, DateSpan
from trading_system.data.universe_files import UniverseStore
from trading_system.domain.market import Instrument, Market, TradingStatus
from trading_system.domain.research import FeatureRow, ForwardLabel
from trading_system.domain.universe import UniverseSnapshot


@dataclass(frozen=True, slots=True)
class ResearchRequest:
    symbol: str
    span: DateSpan
    price_basis: DataSet
    horizons: tuple[int, ...]
    groups: tuple[str, ...]
    signal_time: time
    as_of: datetime
    preview: bool
    verified_universe: bool


@dataclass(slots=True)
class ResearchResult:
    features: list[FeatureRow]
    labels: list[ForwardLabel]
    coverage: int
    members: int
    training: bool


class ResearchService:
    def __init__(self, root: Path, repo: ParquetRepository | None = None) -> None:
        self.root = root
        self.repo = repo if repo is not None else ParquetRepository(root / "toss")

    def calculate(self, request: ResearchRequest) -> ResearchResult:
        if request.price_basis not in (DataSet.RAW_PRICE, DataSet.ADJUSTED_PRICE):
            raise DataError("원주가 또는 수정주가 일봉을 선택하세요.")
        benchmarks = {
            market: read_bars(
                self.repo,
                DataSet.BENCHMARK,
                Instrument(market.value, market, market.value, TradingStatus.ACTIVE),
            )
            for market in Market
        }
        calendar = sorted(set().union(*(rows.keys() for rows in benchmarks.values())))
        if not calendar:
            raise DataError("먼저 KOSPI·KOSDAQ 지수 일봉을 수집하세요.")

        signal_dates = [day for day in calendar if request.span.start <= day <= request.span.end]
        if not signal_dates:
            raise DataError("기간에 해당하는 지수 거래일이 없습니다.")
        cohorts = self._cohorts(signal_dates, request)
        markets = {symbol: market for group in cohorts.values() for symbol, market in group.items()}
        if not markets:
            raise DataError("기간에 검증된 월별 유니버스가 없습니다.")

        prices = {}
        flows = {}
        by_market: dict[Market, set[str]] = defaultdict(set)
        for code, market in markets.items():
            instrument = Instrument(code, market, code, TradingStatus.UNKNOWN)
            prices[code] = read_bars(self.repo, request.price_basis, instrument)
            if "flow" in request.groups or "cross_section" in request.groups:
                flows[code] = read_flows(self.repo, code)
            by_market[market].add(code)

        indices = {day: index for index, day in enumerate(calendar)}
        window = calendar[max(0, indices[signal_dates[0]] - 79) : indices[signal_dates[-1]] + 1]
        turnover = (
            read_turnover(self.root, window, by_market)
            if {"liquidity", "cross_section"}.intersection(request.groups)
            else {}
        )
        macro = (
            read_macro(self.root / "research_inputs/macro.csv") if "macro" in request.groups else {}
        )
        cutoffs = {day: datetime.combine(day, request.signal_time, KST) for day in signal_dates}
        sectors = (
            read_sectors(self.root / "research_inputs/sectors.csv", signal_dates, cutoffs)
            if "cross_section" in request.groups
            else {}
        )
        features = make_features(
            FeatureData(prices, benchmarks, turnover, flows, macro),
            calendar,
            signal_dates,
            cohorts,
            as_of=request.as_of,
            signal_time=request.signal_time,
            groups=request.groups,
            preview=request.preview,
            sectors=sectors,
        )
        labels = generate_labels(
            prices,
            benchmarks,
            calendar,
            signal_dates,
            cohorts,
            horizons=request.horizons,
            as_of=request.as_of,
        )
        training = (
            request.verified_universe and not request.preview and bool(features) and bool(labels)
        )
        return ResearchResult(features, labels, len(signal_dates), len(markets), training)

    def save(self, result: ResearchResult, request: ResearchRequest) -> Path:
        if not result.features and not result.labels:
            raise DataError("저장할 특징과 라벨이 없습니다.")
        metadata = {
            "as_of": request.as_of,
            "start": request.span.start,
            "end": request.span.end,
            "symbol": request.symbol,
            "price_basis": request.price_basis.value,
            "horizons": request.horizons,
            "groups": request.groups,
            "signal_time_kst": request.signal_time,
            "price_preview": request.preview,
            "verified_universe": request.verified_universe,
            "training": result.training,
        }
        return save_research(
            self.root / "research",
            result.features,
            result.labels,
            metadata,
            training=result.training,
        )

    def _cohorts(
        self, dates: list[date], request: ResearchRequest
    ) -> dict[date, dict[str, Market]]:
        if not request.verified_universe:
            instrument = instrument_for(self.repo, request.symbol)
            return {day: {instrument.symbol: instrument.market} for day in dates}
        store = UniverseStore(self.root / "universe")
        monthly: dict[date, UniverseSnapshot | None] = {
            month: store.load(month) for month in {day.replace(day=1) for day in dates}
        }
        cohorts: dict[date, dict[str, Market]] = {}
        for day in dates:
            snapshot = monthly[day.replace(day=1)]
            if snapshot is not None and not snapshot.preliminary and snapshot.cutoff < day:
                cohorts[day] = {row.symbol: row.market for row in snapshot.rows if row.included}
        return cohorts
