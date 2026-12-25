from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from math import sqrt
from statistics import fmean, pstdev

from trading_system.application.backtest_risk import (
    Portfolio,
    cash_charge,
    execution_price,
    fraction,
    price_band,
)
from trading_system.data.types import DataError
from trading_system.domain.backtest import (
    ZERO,
    Allocation,
    BacktestRequest,
    BacktestResult,
    EquityPoint,
    Execution,
    Holding,
    MarketEvent,
    MarketTape,
    PendingOrder,
    RiskEvent,
    Signal,
    Strategy,
)
from trading_system.domain.market import DailyBar, Market
from trading_system.domain.trading import OrderRequest, OrderStatus, Side


def make_order(day: date, symbol: str, side: Side, shares: int, reason: str) -> PendingOrder:
    request = OrderRequest(f"{day}:{symbol}:{side.value}", symbol, side, shares, day)
    return PendingOrder(request, reason)


class BacktestEngine:
    def __init__(
        self,
        tape: MarketTape,
        request: BacktestRequest,
        signals: Mapping[date, Mapping[str, Signal]] | None = None,
    ) -> None:
        self.tape = tape
        self.request = request
        self.policy = request.policy
        self.signals = signals or {}
        self.portfolio = Portfolio(Decimal(request.capital))
        self.closed_symbols: set[str] = set()

    def run(self) -> BacktestResult:
        self.portfolio = Portfolio(Decimal(self.request.capital))
        self.closed_symbols = {
            symbol
            for (day, symbol), event in self.tape.events.items()
            if day < self.request.start and event is MarketEvent.DELISTED
        }

        curve: list[EquityPoint] = []
        orders: list[Execution] = []
        risks: list[RiskEvent] = []
        pending: list[PendingOrder] = []
        peak = previous_equity = Decimal(self.request.capital)
        halted = False
        portfolio = self.portfolio
        sessions = self.tape.sessions
        indices = [
            i for i, day in enumerate(sessions) if self.request.start <= day <= self.request.end
        ]
        if len(indices) < 2:
            raise DataError("선택 기간에 지수 거래일이 2개 이상 필요합니다.")
        for index in indices:
            day = sessions[index]
            previous = sessions[index - 1] if index else None
            portfolio.settle(index)
            todays = {symbol: rows[day] for symbol, rows in self.tape.prices.items() if day in rows}
            self._apply_events(day, risks)
            for symbol in portfolio.holdings:
                if symbol in todays and self._tradable(day, symbol, todays[symbol]):
                    bar = todays[symbol]
                    prior = self.tape.prices[symbol].get(previous) if previous else None
                    if prior:
                        floor, ceiling = price_band(prior.close)
                        if not floor <= bar.open <= ceiling:
                            raise DataError(f"{day} {symbol} 원주가의 가격 연속성을 확인하세요.")
                    portfolio.marks[symbol] = bar.open
            for order in pending:
                execution = self._execute(index, day, previous, todays, order)
                orders.append(execution)
                if execution.status in (OrderStatus.REJECTED, OrderStatus.PARTIAL):
                    risks.append(RiskEvent(day, execution.reason, order.request.symbol))

            stale = 0
            for symbol in portfolio.holdings:
                if symbol in todays and self._tradable(day, symbol, todays[symbol]):
                    portfolio.marks[symbol] = todays[symbol].close
                else:
                    stale += 1
            equity = portfolio.equity
            peak = max(peak, equity)
            drawdown = float(equity / peak - 1)
            daily = float(equity / previous_equity - 1) if previous_equity else 0.0
            daily_stop = (
                self.policy.daily_loss_pct > 0 and daily <= -self.policy.daily_loss_pct / 100
            )
            if daily_stop:
                risks.append(RiskEvent(day, "일일 손실 한도 · 다음 시가 신규 매수 중지"))
            if (
                not halted
                and self.policy.max_drawdown_pct > 0
                and drawdown <= -self.policy.max_drawdown_pct / 100
            ):
                halted = True
                risks.append(RiskEvent(day, "낙폭 한도 · 종료일까지 신규 매수 중지"))
            if self.policy.emergency_stop and not curve:
                risks.append(RiskEvent(day, "비상 신규 매수 중지"))
            curve.append(
                EquityPoint(
                    day,
                    equity,
                    portfolio.cash,
                    portfolio.receivable,
                    portfolio.exposure,
                    drawdown,
                    stale,
                )
            )
            previous_equity = equity
            if index == indices[-1]:
                break
            pending = self._exits(index, day, todays)
            if not (halted or daily_stop or self.policy.emergency_stop):
                pending.extend(self._entries(index, day, todays, risks))

        benchmarks: dict[Market, dict[date, float]] = {}
        for market, closes in self.tape.benchmarks.items():
            if curve[0].session not in closes:
                continue
            base = closes[curve[0].session]
            benchmarks[market] = {
                point.session: float(closes[point.session] / base - 1)
                for point in curve
                if point.session in closes
            }
        metrics = calculate_metrics(self.request, curve, orders)
        for market, series in benchmarks.items():
            if len(series) == len(curve):
                metrics[f"excess_{market.value}"] = (
                    float(curve[-1].equity / self.request.capital - 1) - series[curve[-1].session]
                )
        return BacktestResult(
            curve,
            orders,
            risks,
            dict(portfolio.holdings),
            dict(portfolio.marks),
            metrics,
            benchmarks,
        )

    def _apply_events(self, day: date, risks: list[RiskEvent]) -> None:
        for symbol in self.tape.prices:
            event = self.tape.events.get((day, symbol))
            if event is MarketEvent.DELISTED:
                self.closed_symbols.add(symbol)
                risks.append(RiskEvent(day, "상장폐지 · 마지막 평가가 유지, 회수금 미확정", symbol))
            if event is MarketEvent.CORPORATE_ACTION:
                if symbol in self.portfolio.holdings:
                    raise DataError(
                        f"{day} {symbol} 기업행동의 권리·수량 자료가 없어 계산을 중단했습니다."
                    )
                risks.append(RiskEvent(day, "기업행동일 · 주문 체결 제외", symbol))

    def _tradable(self, day: date, symbol: str, bar: DailyBar) -> bool:
        return (
            bar.volume > 0
            and symbol not in self.closed_symbols
            and ((day, symbol) not in self.tape.events)
        )

    def _execute(
        self,
        index: int,
        day: date,
        previous: date | None,
        todays: Mapping[str, DailyBar],
        order: PendingOrder,
    ) -> Execution:
        request = order.request
        symbol = request.symbol
        bar = todays.get(symbol)
        prior = self.tape.prices[symbol].get(previous) if previous else None
        if bar is None or not self._tradable(day, symbol, bar):
            return Execution(order, day, OrderStatus.CANCELED, "일봉 누락·거래 불가")
        if prior is None or not prior.volume:
            return Execution(order, day, OrderStatus.CANCELED, "직전 거래일 유효 일봉 없음")

        floor, ceiling = price_band(prior.close)
        if not floor <= bar.open <= ceiling:
            if symbol in self.portfolio.holdings:
                raise DataError(
                    f"{day} {symbol} 시가가 추정 가격제한폭 밖입니다. 원주가를 확인하세요."
                )
            return Execution(order, day, OrderStatus.CANCELED, "가격 연속성 미확인")
        price = execution_price(bar.open, request.side, self.policy.slippage_bps)
        if (
            request.side is Side.BUY
            and (bar.open >= ceiling or price > ceiling)
            or request.side is Side.SELL
            and (bar.open <= floor or price < floor)
        ):
            return Execution(
                order, day, OrderStatus.CANCELED, "시가 또는 체결가가 가격제한폭에 도달"
            )

        portfolio = self.portfolio
        capacity = int(prior.volume * fraction(self.policy.participation_pct))
        quantity = min(request.quantity, capacity)
        reason = "직전 거래량 참여 한도" if quantity < request.quantity else ""
        if quantity <= 0:
            return Execution(order, day, OrderStatus.CANCELED, reason)
        if request.side is Side.BUY:
            quantity, limit = portfolio.allow_buy(
                symbol,
                price,
                quantity,
                self.policy,
                self.tape.sectors.get(request.signal_session, {}),
            )
            if limit:
                reason = limit
            if quantity <= 0:
                return Execution(order, day, OrderStatus.REJECTED, reason)
        return self._fill(index, day, order, bar, price, quantity, reason)

    def _fill(
        self,
        index: int,
        day: date,
        order: PendingOrder,
        bar: DailyBar,
        price: Decimal,
        quantity: int,
        reason: str,
    ) -> Execution:
        portfolio = self.portfolio
        symbol = order.request.symbol
        buying = order.request.side is Side.BUY
        notional = price * quantity
        bps = self.policy.buy_fee_bps if buying else self.policy.sell_fee_bps
        fee = cash_charge(notional, bps)
        tax = ZERO
        pnl = None
        holding_sessions = None
        if buying:
            portfolio.cash -= notional + fee
            portfolio.holdings[symbol] = Holding(
                quantity, notional + fee, index, bar.instrument.market
            )
            portfolio.marks[symbol] = bar.open
        else:
            holding = portfolio.holdings[symbol]
            tax = cash_charge(notional, self._tax(bar.instrument.market, day))
            proceeds = notional - fee - tax
            basis = holding.basis * quantity / holding.shares
            pnl = proceeds - basis
            holding_sessions = index - holding.opened
            holding.shares -= quantity
            holding.basis -= basis
            if not holding.shares:
                del portfolio.holdings[symbol]
            if self.policy.settlement_days:
                settle = index + self.policy.settlement_days
                portfolio.unsettled[settle] = portfolio.unsettled.get(settle, ZERO) + proceeds
            else:
                portfolio.cash += proceeds
        status = OrderStatus.FILLED if quantity == order.request.quantity else OrderStatus.PARTIAL
        return Execution(
            order,
            day,
            status,
            reason or order.reason,
            quantity,
            bar.open,
            price,
            fee,
            tax,
            abs(price - bar.open) * quantity,
            pnl,
            holding_sessions,
        )

    def _tax(self, market: Market, day: date) -> float:
        return next(
            (
                bps
                for effective, bps in reversed(self.tape.tax_schedule.get(market, ()))
                if effective <= day
            ),
            self.policy.tax_bps,
        )

    def _exits(
        self,
        index: int,
        day: date,
        todays: Mapping[str, DailyBar],
    ) -> list[PendingOrder]:
        pending = []
        for symbol, position in self.portfolio.holdings.items():
            bar = todays.get(symbol)
            if (
                position.exit_reason is None
                and bar
                and self._tradable(day, symbol, bar)
                and self.policy.stop_loss_pct
                and bar.close * position.shares
                <= position.basis * (1 - fraction(self.policy.stop_loss_pct))
            ):
                position.exit_reason = "종가 손절"
            if (
                position.exit_reason is None
                and index - position.opened + 1 >= self.policy.holding_days
            ):
                position.exit_reason = "최대 보유 기간"
            if position.exit_reason and symbol not in self.closed_symbols:
                pending.append(
                    make_order(day, symbol, Side.SELL, position.shares, position.exit_reason)
                )
        return pending

    def _entries(
        self, index: int, day: date, todays: Mapping[str, DailyBar], risks: list[RiskEvent]
    ) -> list[PendingOrder]:
        weights: dict[str, float] = {}
        scores: dict[str, float] = {}
        strategy = self.request.strategy
        for symbol, bar in todays.items():
            if symbol in self.portfolio.holdings or not self._tradable(day, symbol, bar):
                continue
            if strategy is Strategy.MODEL:
                signal = self.signals.get(day, {}).get(symbol)
                if signal is None:
                    continue
                policy = self.policy
                hurdle = (
                    policy.buy_fee_bps
                    + policy.sell_fee_bps
                    + self._tax(bar.instrument.market, day)
                    + 2 * policy.slippage_bps
                    + policy.min_edge_bps
                )
                if signal.expected_return is not None and signal.expected_return <= hurdle / 10_000:
                    risks.append(RiskEvent(day, "예상 수익률이 비용·진입 기준 이하", symbol))
                    continue
                scores[symbol] = signal.score
            elif strategy is Strategy.MOMENTUM:
                history = self._close_history(symbol, index, 6)
                if len(history) < 6 or history[-1] <= history[0]:
                    continue
                scores[symbol] = history[-1] / history[0] - 1
            else:
                scores[symbol] = 0.0
            if self.policy.allocation is Allocation.VOLATILITY:
                history = self._close_history(symbol, index, 21)
                if len(history) < 21:
                    del scores[symbol]
                    continue
                change = [
                    right / left - 1 for left, right in zip(history[:-1], history[1:], strict=True)
                ]
                weights[symbol] = 1 / max(pstdev(change), 0.001)
            else:
                weights[symbol] = 1.0

        room = self.policy.max_positions - len(self.portfolio.holdings)
        chosen = sorted(scores, key=lambda key: (-scores[key], key))[:room]
        total_weight = sum(weights[code] for code in chosen)
        equity = self.portfolio.equity
        budget = max(
            ZERO, equity * fraction(self.policy.max_exposure_pct) - self.portfolio.exposure
        )
        cap = equity * fraction(self.policy.max_symbol_pct)
        pending = []
        for symbol in chosen:
            amount = min(cap, budget * Decimal(str(weights[symbol] / total_weight)))
            shares = int(amount // todays[symbol].close)
            if shares > 0:
                pending.append(make_order(day, symbol, Side.BUY, shares, strategy.value))
            else:
                risks.append(RiskEvent(day, "배분 한도에서 1주 확보 불가", symbol))
        return pending

    def _close_history(self, symbol: str, index: int, length: int) -> list[float]:
        window = self.tape.sessions[max(0, index + 1 - length) : index + 1]
        bars = self.tape.prices[symbol]
        return [
            float(bars[day].close)
            for day in window
            if day in bars and bars[day].volume and (day, symbol) not in self.tape.events
        ]


def calculate_metrics(
    request: BacktestRequest,
    curve: list[EquityPoint],
    orders: list[Execution],
) -> dict[str, float | int | None]:
    filled = [order for order in orders if order.filled and order.price is not None]
    pnl = [float(order.pnl) for order in filled if order.pnl is not None]
    gains = sum(value for value in pnl if value > 0)
    losses = -sum(value for value in pnl if value < 0)
    previous = float(request.capital)
    returns = []
    for point in curve:
        value = float(point.equity)
        returns.append(value / previous - 1 if previous else 0.0)
        previous = value
    mean = fmean(returns)
    volatility = pstdev(returns)
    downside = sqrt(fmean(min(value, 0) ** 2 for value in returns))
    max_drawdown = min(point.drawdown for point in curve)
    total = float(curve[-1].equity / request.capital - 1)
    years = (curve[-1].session - curve[0].session).days / 365.25
    annual = (1 + total) ** (1 / years) - 1 if years >= 1 else None
    return {
        "total_return": total,
        "cagr": annual,
        "max_drawdown": max_drawdown,
        "sharpe": sqrt(252) * mean / volatility if volatility else None,
        "sortino": sqrt(252) * mean / downside if downside else None,
        "calmar": annual / abs(max_drawdown) if annual is not None and max_drawdown else None,
        "fills": len(filled),
        "closed_fills": len(pnl),
        "buy_fills": sum(order.order.request.side is Side.BUY for order in filled),
        "win_rate": sum(value > 0 for value in pnl) / len(pnl) if pnl else None,
        "profit_factor": gains / losses if losses else None,
        "mean_pnl": fmean(pnl) if pnl else None,
        "mean_holding": fmean(
            order.holding_sessions for order in filled if order.holding_sessions is not None
        )
        if pnl
        else None,
        "turnover": sum(
            float(order.price) * order.filled for order in filled if order.price is not None
        )
        / fmean(float(point.equity) for point in curve),
        "fees": float(sum(order.fee for order in filled)),
        "tax": float(sum(order.tax for order in filled)),
        "slippage": float(sum(order.slippage for order in filled)),
        "rejected": sum(order.status is OrderStatus.REJECTED for order in orders),
        "canceled": sum(order.status is OrderStatus.CANCELED for order in orders),
        "partial": sum(order.status is OrderStatus.PARTIAL for order in orders),
    }
