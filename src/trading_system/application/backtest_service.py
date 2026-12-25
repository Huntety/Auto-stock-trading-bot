from collections.abc import Mapping, Sequence
from dataclasses import asdict
from datetime import UTC, date, datetime, time
from decimal import Decimal
from math import isfinite
from pathlib import Path
from typing import Any
from uuid import uuid4

from trading_system.application.backtest_engine import BacktestEngine
from trading_system.application.market_models import benchmark_bars
from trading_system.data.model_store import ModelStore, read_json, write_json
from trading_system.data.repository import ParquetRepository
from trading_system.data.research_inputs import instrument_for, read_bars, read_sectors
from trading_system.data.types import KST, DataError, DataSet, kr_symbol
from trading_system.data.universe_files import csv_rows
from trading_system.domain.backtest import (
    BacktestPolicy,
    BacktestRequest,
    MarketEvent,
    MarketTape,
    Signal,
    Strategy,
)
from trading_system.domain.market import DailyBar, Instrument, Market, TradingStatus


class BacktestService:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.repo = ParquetRepository(root / "toss")
        self.inputs = root / "backtest_inputs"
        self.runs = root / "backtest" / "runs"
        self.models = ModelStore(root)

    def symbols(self) -> list[str]:
        return sorted(set(self.repo.keys(DataSet.RAW_PRICE)) & set(self.repo.keys(DataSet.DETAILS)))

    def indices(self) -> dict[Market, dict[date, DailyBar]]:
        return {market: benchmark_bars(self.root, market) for market in Market}

    def model_versions(self) -> dict[str, dict[str, Any]]:
        return {
            model["id"]: model
            for model in self.models.manifests("experiments")
            if model.get("family") == "stocks"
        }

    def run(
        self,
        request: BacktestRequest,
        symbols: Sequence[str],
        model_id: str | None,
        indices: Mapping[Market, Mapping[date, DailyBar]],
    ) -> dict[str, Any]:
        dates = sorted(set().union(*(series.keys() for series in indices.values())))
        if sum(request.start <= day <= request.end for day in dates) < 2:
            raise DataError(
                "기간 내 지수 거래일이 부족합니다. 데이터 관리에서 지수 일봉을 수집하세요."
            )
        signals: dict[date, dict[str, Signal]] = {}
        run_ids: list[str] = []
        signal_time = time(18)
        if request.strategy is Strategy.MODEL:
            if model_id is None:
                raise DataError("저장된 종목 모델 버전을 선택하세요.")
            signals, markets, run_ids, signal_time = self._model_signals(request, model_id)
            instruments = {
                symbol: Instrument(symbol, market, symbol, TradingStatus.UNKNOWN)
                for symbol, market in markets.items()
            }
        else:
            instruments = {
                symbol: instrument_for(self.repo, symbol) for symbol in sorted(set(symbols))
            }
            model_id = None
        if not instruments:
            raise DataError("백테스트에 사용할 종목을 선택하세요.")
        prices = {
            symbol: read_bars(self.repo, DataSet.RAW_PRICE, instrument)
            for symbol, instrument in instruments.items()
        }
        active = {
            symbol: bars
            for symbol, bars in prices.items()
            if any(request.start <= session <= request.end for session in bars)
        }
        if not active:
            raise DataError("선택한 종목과 기간의 원주가 일봉이 없습니다.")
        tape = self.market_tape(
            tuple(dates),
            active,
            {
                market: {day: bar.close for day, bar in series.items()}
                for market, series in indices.items()
            },
            request.policy,
            signal_time,
        )
        result = BacktestEngine(tape, request, signals).run()
        output: dict[str, Any] = {
            "schema": 1,
            "id": uuid4().hex,
            "created_at": datetime.now(UTC),
            "request": asdict(request),
            "model_id": model_id,
            "prediction_runs": run_ids,
            "symbols": sorted(instruments),
            "missing_symbols": sorted(instruments.keys() - active),
            "tax_schedule": {
                market: [{"effective_on": day, "sell_tax_bps": bps} for day, bps in schedule]
                for market, schedule in tape.tax_schedule.items()
            },
            "market_events": [
                dict(date=day, symbol=symbol, event=event)
                for (day, symbol), event in sorted(tape.events.items())
                if request.start <= day <= request.end and symbol in active
            ],
            "equity": [asdict(point) for point in result.equity],
            "orders": [asdict(order) for order in result.orders],
            "risks": [asdict(event) for event in result.risks],
            "holdings": {
                symbol: {**asdict(holding), "last_price": result.marks[symbol]}
                for symbol, holding in result.holdings.items()
            },
            "metrics": result.metrics,
            "benchmarks": {
                market: {day.isoformat(): value for day, value in series.items()}
                for market, series in result.benchmarks.items()
            },
        }
        self.runs.mkdir(parents=True, exist_ok=True)
        target = self.runs / f"{output['id']}.json"
        temp = target.with_suffix(".tmp")
        try:
            write_json(temp, output)
            temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)
        return read_json(target)

    def market_tape(
        self,
        sessions: tuple[date, ...],
        prices: Mapping[str, Mapping[date, DailyBar]],
        indices: Mapping[Market, Mapping[date, Decimal]],
        policy: BacktestPolicy,
        signal_time: time,
    ) -> MarketTape:
        sectors = {}
        if policy.max_sector_pct:
            cutoffs = {day: datetime.combine(day, signal_time, KST) for day in sessions}
            sectors = read_sectors(self.root / "research_inputs/sectors.csv", sessions, cutoffs)
        return MarketTape(
            sessions, prices, indices, sectors, self._market_events(), self._tax_schedule()
        )

    def _model_signals(
        self,
        request: BacktestRequest,
        model_id: str,
    ) -> tuple[dict[date, dict[str, Signal]], dict[str, Market], list[str], time]:
        _, version = self.models.version(model_id)
        if version.get("family") != "stocks":
            raise DataError("종목 순위·수익률 모델을 선택하세요.")
        predict_after = date.fromisoformat(version["predict_after"])
        signal_time = time.fromisoformat(version["source"]["signal_time_kst"])
        output: dict[date, dict[str, Signal]] = {}
        markets: dict[str, Market] = {}
        selected = []
        for run in self.models.manifests("predictions"):
            if run.get("model_id") != model_id or run.get("family") != "stocks":
                continue
            day = date.fromisoformat(run["session"])
            if not request.start <= day < request.end or day <= predict_after or day in output:
                continue
            source = run["source"]
            if source.get("preview") is not False or source.get("complete_universe") is not True:
                continue
            if source.get("signal_time_kst") != signal_time.isoformat():
                continue
            rows = {}
            for row in run["rows"]:
                estimate = row["returns"].get(str(request.policy.holding_days))
                score = row.get("rank_score")
                if not (
                    isinstance(estimate, (int, float))
                    and isfinite(estimate)
                    and isinstance(score, (int, float))
                    and isfinite(score)
                ):
                    continue
                symbol = kr_symbol(row["symbol"])
                rows[symbol] = Signal(score, estimate)
                markets[symbol] = Market(row["market"])
            if rows:
                output[day] = rows
                selected.append(run["id"])
        if not output:
            raise DataError("기간과 보유일에 맞는 전체 유니버스 검증 예측이 없습니다.")
        return output, markets, selected, signal_time

    def _market_events(self) -> dict[tuple[date, str], MarketEvent]:
        path = self.inputs / "market_events.csv"
        if not path.exists():
            return {}
        output: dict[tuple[date, str], MarketEvent] = {}
        try:
            rows = csv_rows(path.read_bytes(), {"session", "symbol", "event"}, path.name)
            for row in rows:
                key = (date.fromisoformat(row["session"]), kr_symbol(row["symbol"]))
                if key in output:
                    raise ValueError("duplicate market event")
                output[key] = MarketEvent(row["event"])
        except ValueError as error:
            raise DataError(
                "market_events.csv의 날짜, 이벤트 또는 중복 행을 확인하세요."
            ) from error
        return output

    def _tax_schedule(self) -> dict[Market, tuple[tuple[date, float], ...]]:
        path = self.inputs / "sell_tax.csv"
        if not path.exists():
            return {}
        output: dict[Market, dict[date, float]] = {}
        try:
            rows = csv_rows(
                path.read_bytes(), {"effective_on", "market", "sell_tax_bps"}, path.name
            )
            for row in rows:
                day = date.fromisoformat(row["effective_on"])
                bps = float(row["sell_tax_bps"])
                dates = output.setdefault(Market(row["market"]), {})
                if not 0 <= bps <= 1000 or day in dates:
                    raise ValueError("invalid or duplicate tax rate")
                dates[day] = bps
        except ValueError as error:
            raise DataError("sell_tax.csv의 날짜, 시장, 세율 또는 중복 행을 확인하세요.") from error
        return {market: tuple(sorted(dates.items())) for market, dates in output.items()}
