"""
포트폴리오 회계 로직 — 잔고/포지션/손익 관리.

이 클래스는 "루프"를 갖지 않습니다. 순수하게 "매수/매도가 일어나면
잔고와 포지션이 어떻게 바뀌는가"만 책임집니다. 시간 흐름을 만드는 건
BacktestEngine(과거 데이터 재생)과 TradingExecutor(실시간)의 몫이고,
이 둘이 동일한 Portfolio를 사용함으로써 "백테스트에서 검증한 손익 계산
방식이 실전에서도 똑같이 적용된다"는 걸 보장합니다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from src.utils.config_loader import Config
from src.utils.logger import get_logger


@dataclass
class Position:
    """한 종목의 보유 포지션."""

    symbol: str
    shares: float
    avg_cost: float  # 평균 매입 단가 (수수료 포함)

    @property
    def cost_basis(self) -> float:
        return self.shares * self.avg_cost


@dataclass
class Trade:
    """체결 기록 (감사/디버깅용)."""

    date: pd.Timestamp
    symbol: str
    side: str  # "buy" 또는 "sell"
    shares: float
    price: float
    commission: float


class InsufficientCashError(Exception):
    """매수하려는데 현금이 부족할 때 발생."""


class InsufficientSharesError(Exception):
    """매도하려는데 보유 수량이 부족할 때 발생."""


class Portfolio:
    """현금, 포지션, 거래내역을 관리하는 회계 클래스."""

    def __init__(
        self,
        initial_cash: float | None = None,
        commission: float | None = None,
        slippage: float | None = None,
    ):
        cfg = Config()
        self.initial_cash = initial_cash if initial_cash is not None else cfg.get("backtest.initial_cash", 10_000_000)
        self.commission_rate = (
            commission if commission is not None else cfg.get("backtest.commission", 0.00015)
        )
        self.slippage_rate = (
            slippage if slippage is not None else cfg.get("backtest.slippage", 0.001)
        )

        self.cash: float = self.initial_cash
        self.positions: dict[str, Position] = {}
        self.trade_history: list[Trade] = []
        self.equity_history: list[dict] = []  # [{date, cash, positions_value, total_equity}, ...]

        self.logger = get_logger(self.__class__.__name__)

    # ---- 매매 실행 ----

    def buy(self, date: pd.Timestamp, symbol: str, price: float, shares: float) -> None:
        """시장가 매수를 실행합니다. 슬리피지는 불리한 방향(더 비싸게)으로 적용됩니다."""
        if shares <= 0:
            raise ValueError(f"매수 수량은 0보다 커야 합니다: {shares}")

        exec_price = price * (1 + self.slippage_rate)
        gross_cost = exec_price * shares
        commission = gross_cost * self.commission_rate
        total_cost = gross_cost + commission

        if total_cost > self.cash:
            raise InsufficientCashError(
                f"현금 부족: 필요 {total_cost:,.0f}, 보유 {self.cash:,.0f} "
                f"({symbol} {shares}주 @ {exec_price:,.2f})"
            )

        self.cash -= total_cost

        if symbol in self.positions:
            pos = self.positions[symbol]
            new_shares = pos.shares + shares
            new_avg_cost = (pos.cost_basis + total_cost) / new_shares
            self.positions[symbol] = Position(symbol, new_shares, new_avg_cost)
        else:
            avg_cost = total_cost / shares
            self.positions[symbol] = Position(symbol, shares, avg_cost)

        self.trade_history.append(Trade(date, symbol, "buy", shares, exec_price, commission))
        self.logger.debug(f"{date.date()} BUY {symbol} {shares}주 @ {exec_price:,.2f}")

    def sell(self, date: pd.Timestamp, symbol: str, price: float, shares: float) -> None:
        """시장가 매도를 실행합니다."""
        if shares <= 0:
            raise ValueError(f"매도 수량은 0보다 커야 합니다: {shares}")

        if symbol not in self.positions or self.positions[symbol].shares < shares:
            held = self.positions[symbol].shares if symbol in self.positions else 0
            raise InsufficientSharesError(
                f"보유 수량 부족: {symbol} 매도 요청 {shares}주, 보유 {held}주"
            )

        exec_price = price * (1 - self.slippage_rate)
        gross_proceeds = exec_price * shares
        commission = gross_proceeds * self.commission_rate
        net_proceeds = gross_proceeds - commission

        self.cash += net_proceeds

        pos = self.positions[symbol]
        remaining = pos.shares - shares
        if remaining <= 1e-9:
            del self.positions[symbol]
        else:
            self.positions[symbol] = Position(symbol, remaining, pos.avg_cost)

        self.trade_history.append(Trade(date, symbol, "sell", shares, exec_price, commission))
        self.logger.debug(f"{date.date()} SELL {symbol} {shares}주 @ {exec_price:,.2f}")

    # ---- 평가/스냅샷 ----

    def positions_value(self, current_prices: dict[str, float]) -> float:
        """현재가 기준 보유 포지션 총 평가액."""
        total = 0.0
        for symbol, pos in self.positions.items():
            if symbol not in current_prices:
                self.logger.warning(f"{symbol}의 현재가가 없어 마지막 평균단가로 평가합니다.")
                total += pos.cost_basis
                continue
            total += pos.shares * current_prices[symbol]
        return total

    def total_equity(self, current_prices: dict[str, float]) -> float:
        return self.cash + self.positions_value(current_prices)

    def record_snapshot(self, date: pd.Timestamp, current_prices: dict[str, float]) -> None:
        """매 시점(하루/매틱)마다 자산 상태를 기록합니다. 성과지표 계산의 원천 데이터."""
        pos_value = self.positions_value(current_prices)
        self.equity_history.append(
            {
                "date": date,
                "cash": self.cash,
                "positions_value": pos_value,
                "total_equity": self.cash + pos_value,
            }
        )

    def equity_curve(self) -> pd.Series:
        """시간순 총자산 곡선을 반환합니다 (metrics.py 입력용)."""
        if not self.equity_history:
            raise RuntimeError("기록된 스냅샷이 없습니다. record_snapshot()을 먼저 호출하세요.")
        df = pd.DataFrame(self.equity_history).set_index("date")
        return df["total_equity"]
