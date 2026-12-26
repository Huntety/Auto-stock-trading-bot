from collections.abc import Mapping
from dataclasses import asdict, replace
from datetime import date, time
from pathlib import Path
from typing import Any

from trading_system.application.backtest_engine import BacktestEngine
from trading_system.application.backtest_service import BacktestService
from trading_system.application.model_training import StockSample
from trading_system.application.sequence_networks import LSTM, TRANSFORMER
from trading_system.application.validation_stocks import EQUAL, MOMENTUM, RANK, RETURNS
from trading_system.data.research_inputs import read_bars
from trading_system.data.types import DataError, DataSet
from trading_system.domain.backtest import (
    BacktestPolicy,
    BacktestRequest,
    Signal,
    Strategy,
)
from trading_system.domain.market import DailyBar, Instrument, Market, TradingStatus


def replay_scores(
    root: Path,
    cohorts: Mapping[date, list[StockSample]],
    predictions: Mapping[str, dict[date, dict[str, float]]],
    indices: Mapping[Market, Mapping[date, DailyBar]],
    policy: BacktestPolicy,
    horizon: int,
    top_k: int,
    signal_time: time,
) -> list[dict[str, Any]]:
    forecasts = predictions[RANK]
    start = min(forecasts)
    end = max(row.exit_day for day in forecasts for row in cohorts[day])
    service = BacktestService(root)
    symbols = {row.symbol: row.market for day in forecasts for row in cohorts[day]}
    charts = {
        market: {day: bar.close for day, bar in group.items()} for market, group in indices.items()
    }
    prices = {
        code: read_bars(
            service.repo, DataSet.RAW_PRICE, Instrument(code, market, code, TradingStatus.UNKNOWN)
        )
        for code, market in symbols.items()
    }
    for day in forecasts:
        if any(
            row.entry_day not in prices[row.symbol] or row.exit_day not in prices[row.symbol]
            for row in cohorts[day]
        ):
            raise DataError(
                "일부 검증 종목의 원주가 진입·청산 일봉이 없어 민감도 재생을 생략했습니다."
            )
    calendar = tuple(sorted(set().union(*(series.keys() for series in charts.values()))))
    tape = service.market_tape(calendar, prices, charts, policy, signal_time)
    default = replace(policy, holding_days=horizon, max_positions=min(top_k, policy.max_positions))
    profiles = {
        "기본": default,
        "수수료·슬리피지 2배": replace(
            default,
            buy_fee_bps=min(1000, 2 * default.buy_fee_bps),
            sell_fee_bps=min(1000, 2 * default.sell_fee_bps),
            slippage_bps=min(1000, 2 * default.slippage_bps),
        ),
        "총노출 절반": replace(default, max_exposure_pct=default.max_exposure_pct / 2),
    }
    result = []
    for scenario, settings in profiles.items():
        # Evaluate the same signal ranking in each scenario, with a shared sizing/execution policy.
        for name in (RANK, RETURNS, MOMENTUM, EQUAL, LSTM, TRANSFORMER):
            if name not in predictions:
                continue
            signals = {
                day: {symbol: Signal(score, None) for symbol, score in values.items()}
                for day, values in predictions[name].items()
            }
            request = BacktestRequest(start, end, 10_000_000, Strategy.MODEL, settings)
            metrics = BacktestEngine(tape, request, signals).run().metrics
            result.append(
                {
                    "model": name,
                    "scenario": scenario,
                    "start": start,
                    "end": end,
                    "policy": asdict(settings),
                    **metrics,
                }
            )
    return result
