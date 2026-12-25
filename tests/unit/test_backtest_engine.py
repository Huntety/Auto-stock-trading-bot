from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest
from backtest_fixtures import CODE, bar
from model_fixtures import DAYS

from trading_system.application.backtest_engine import BacktestEngine
from trading_system.application.backtest_risk import execution_price, price_band
from trading_system.data.types import DataError
from trading_system.domain.backtest import (
    BacktestPolicy,
    BacktestRequest,
    MarketEvent,
    MarketTape,
    Signal,
    Strategy,
)
from trading_system.domain.market import Market
from trading_system.domain.trading import OrderStatus, Side


def policy(**overrides: Any) -> BacktestPolicy:
    return replace(
        BacktestPolicy(
            buy_fee_bps=100,
            sell_fee_bps=100,
            tax_bps=200,
            slippage_bps=100,
            max_exposure_pct=100,
            max_symbol_pct=100,
            cash_reserve_pct=0,
            holding_days=1,
            stop_loss_pct=0,
            daily_loss_pct=0,
            max_drawdown_pct=0,
        ),
        **overrides,
    )


def test_exact_execution_costs_net_equity_and_settlement() -> None:
    days = tuple(DAYS[:5])
    bars = {
        day: bar(day, opened)
        for day, opened in zip(days, (1000, 1000, 1100, 1100, 1100), strict=True)
    }
    tape = MarketTape(days, {CODE: bars}, tax_schedule={Market.KOSPI: ((days[2], 200.0),)})
    start = BacktestRequest(days[0], days[-1], 10_000, Strategy.MODEL, policy(tax_bps=0))
    strategy = {days[0]: {CODE: Signal(0.5, 0.2)}, days[2]: {CODE: Signal(0.5, 0.2)}}
    engine = BacktestEngine(tape, start, strategy)
    result = engine.run()
    buy, sell, cash_blocked = result.orders
    assert (buy.order.request.signal_session, buy.session) == (days[0], days[1])
    assert (buy.filled, buy.price, buy.fee, buy.slippage) == (
        9,
        Decimal(1010),
        Decimal(91),
        Decimal(90),
    )
    assert (sell.order.request.signal_session, sell.session) == (days[1], days[2])
    assert (sell.filled, sell.price, sell.fee, sell.tax, sell.slippage) == (
        9,
        Decimal(1089),
        Decimal(98),
        Decimal(196),
        Decimal(99),
    )
    assert sell.pnl == Decimal(326)
    assert cash_blocked.status is OrderStatus.REJECTED
    assert cash_blocked.reason == "가용 현금·현금 비중 한도"
    assert result.equity[2].cash == 819
    assert result.equity[2].receivable == result.equity[3].receivable == 9507
    assert result.equity[4].receivable == 0
    assert result.equity[4].cash == result.equity[4].equity == 10_326
    assert result.metrics["slippage"] == 189
    assert result.metrics["total_return"] == pytest.approx(0.0326)
    assert engine.run().metrics == result.metrics


def test_participation_limit_and_unfilled_exit_retry() -> None:
    days = tuple(DAYS[:5])
    bars = {
        days[0]: bar(days[0], 1000, volume=200),
        days[1]: bar(days[1], 1000),
        days[2]: bar(days[2], 700),
        days[3]: bar(days[3], 750),
        days[4]: bar(days[4], 760),
    }
    params = policy(
        buy_fee_bps=0,
        sell_fee_bps=0,
        tax_bps=0,
        slippage_bps=0,
        emergency_stop=False,
        max_drawdown_pct=4,
    )
    engine = BacktestEngine(
        MarketTape(days, {CODE: bars}),
        BacktestRequest(days[0], days[-1], 10_000, Strategy.EQUAL, params),
    )
    result = engine.run()
    buy, limit_down, retry = result.orders
    assert buy.status is OrderStatus.PARTIAL and buy.filled == 2
    assert limit_down.status is OrderStatus.CANCELED and limit_down.filled == 0
    assert retry.status is OrderStatus.FILLED and retry.filled == 2
    assert retry.session == days[3]
    assert any("낙폭 한도" in event.reason for event in result.risks)


def test_sector_stop_and_emergency_stop() -> None:
    days = tuple(DAYS[:4])
    prices = {day: bar(day, 1000) for day in days}
    source = BacktestRequest(
        days[0],
        days[-1],
        10_000,
        Strategy.EQUAL,
        policy(max_sector_pct=25, slippage_bps=0, buy_fee_bps=0),
    )
    classified = {day: {CODE: "반도체"} for day in days}
    tape = MarketTape(days, {CODE: prices}, sectors=classified)
    allowed = BacktestEngine(tape, source).run()
    assert allowed.orders[0].filled == 2 and allowed.orders[0].reason == "산업군 비중 한도"
    unknown = BacktestEngine(replace(tape, sectors={}), source).run()
    assert unknown.orders and all(row.status is OrderStatus.REJECTED for row in unknown.orders)
    halted = BacktestEngine(
        tape, replace(source, policy=replace(source.policy, emergency_stop=True))
    ).run()
    assert not halted.orders and halted.risks[0].reason == "비상 신규 매수 중지"


def test_stop_loss_respects_next_open_and_daily_halt() -> None:
    days = tuple(DAYS[:5])
    bars = {
        day: bar(day, start, close=end)
        for day, start, end in zip(
            days, (1000, 1000, 950, 970, 980), (1000, 940, 950, 970, 980), strict=True
        )
    }
    limits = policy(
        holding_days=10,
        stop_loss_pct=5,
        daily_loss_pct=4,
        buy_fee_bps=0,
        sell_fee_bps=0,
        tax_bps=0,
        slippage_bps=0,
    )
    source = BacktestRequest(days[0], days[-1], 10_000, Strategy.MODEL, limits)
    signals = {day: {CODE: Signal(0.5, 0.2)} for day in days[:2]}
    result = BacktestEngine(MarketTape(days, {CODE: bars}), source, signals).run()
    assert len(result.orders) == 2
    assert result.orders[1].order.reason == "종가 손절"
    assert result.orders[1].price == 950 and result.orders[1].session == days[2]
    assert any("일일 손실" in event.reason for event in result.risks)


def test_corporate_action_does_not_invent_share_conversion() -> None:
    days = tuple(DAYS[:3])
    prices = {day: bar(day, 1000) for day in days}
    tape = MarketTape(days, {CODE: prices}, events={(days[2], CODE): MarketEvent.CORPORATE_ACTION})
    source = BacktestRequest(days[0], days[-1], 10_000, Strategy.EQUAL, policy(holding_days=5))
    with pytest.raises(DataError, match="기업행동"):
        BacktestEngine(tape, source).run()


def test_adverse_tick_rounding_and_large_price_band() -> None:
    assert execution_price(Decimal(19_990), Side.BUY, 10) == 20_050
    assert execution_price(Decimal(20_050), Side.SELL, 10) == 20_000
    assert price_band(Decimal(9940)) == (Decimal(6960), Decimal(12920))
    assert price_band(Decimal(499_500)) == (Decimal(350_000), Decimal(649_000))


@pytest.mark.parametrize("halted", [False, True])
def test_no_fill_with_missing_or_zero_volume(halted: bool) -> None:
    dates = tuple(DAYS[:3])
    bars = {dates[0]: bar(dates[0], 1000), dates[2]: bar(dates[2], 1000)}
    if halted:
        bars[dates[1]] = bar(dates[1], 1000, volume=0)
    result = BacktestEngine(
        MarketTape(dates, {CODE: bars}),
        BacktestRequest(dates[0], dates[-1], 10_000, Strategy.EQUAL, policy()),
    ).run()
    assert result.orders[0].status is OrderStatus.CANCELED
    assert result.orders[0].reason == "일봉 누락·거래 불가"
