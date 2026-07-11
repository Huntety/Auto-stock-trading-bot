"""
백테스트 성과지표 계산.

Portfolio.equity_curve()가 반환하는 시계열(총자산)을 입력으로 받아
표준적인 성과지표들을 계산합니다. 클래스가 아니라 순수 함수들로
구성해서 다른 곳(예: 리포트 생성, 대시보드)에서도 가볍게 재사용 가능합니다.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def total_return(equity_curve: pd.Series) -> float:
    """전체 기간 총 수익률."""
    return (equity_curve.iloc[-1] / equity_curve.iloc[0]) - 1


def cagr(equity_curve: pd.Series, trading_days_per_year: int = 252) -> float:
    """연환산 복리 수익률(Compound Annual Growth Rate)."""
    n_days = len(equity_curve)
    total_years = n_days / trading_days_per_year
    if total_years <= 0:
        return 0.0
    ratio = equity_curve.iloc[-1] / equity_curve.iloc[0]
    if ratio <= 0:
        return -1.0
    return ratio ** (1 / total_years) - 1


def sharpe_ratio(
    equity_curve: pd.Series,
    risk_free_rate: float = 0.0,
    trading_days_per_year: int = 252,
) -> float:
    """샤프비율. 일별 수익률의 평균/표준편차를 연환산합니다.

    표준편차가 0에 가까우면(전혀 변동 없음) 0을 반환합니다 (무한대 방지).
    """
    daily_returns = equity_curve.pct_change().dropna()
    if daily_returns.std() < 1e-12:
        return 0.0

    daily_rf = risk_free_rate / trading_days_per_year
    excess_returns = daily_returns - daily_rf

    return (excess_returns.mean() / excess_returns.std()) * np.sqrt(trading_days_per_year)


def max_drawdown(equity_curve: pd.Series) -> float:
    """최대 낙폭(MDD). 고점 대비 최대 하락률을 음수(예: -0.23)로 반환합니다."""
    running_max = equity_curve.cummax()
    drawdown = (equity_curve - running_max) / running_max
    return drawdown.min()


def win_rate(trade_returns: pd.Series) -> float:
    """거래별 수익률 시리즈를 받아 승률을 계산합니다 (양수인 거래 비율)."""
    if len(trade_returns) == 0:
        return 0.0
    return (trade_returns > 0).mean()


def calmar_ratio(equity_curve: pd.Series, trading_days_per_year: int = 252) -> float:
    """칼마비율 = CAGR / |MDD|. 낙폭 대비 수익 효율성을 봅니다."""
    mdd = max_drawdown(equity_curve)
    if abs(mdd) < 1e-12:
        return 0.0
    return cagr(equity_curve, trading_days_per_year) / abs(mdd)


def summary(equity_curve: pd.Series, trade_returns: pd.Series | None = None) -> dict:
    """주요 지표를 한 번에 딕셔너리로 반환합니다 (리포트/로그 출력용)."""
    result = {
        "total_return": total_return(equity_curve),
        "cagr": cagr(equity_curve),
        "sharpe_ratio": sharpe_ratio(equity_curve),
        "max_drawdown": max_drawdown(equity_curve),
        "calmar_ratio": calmar_ratio(equity_curve),
    }
    if trade_returns is not None:
        result["win_rate"] = win_rate(trade_returns)
        result["num_trades"] = len(trade_returns)
    return result
