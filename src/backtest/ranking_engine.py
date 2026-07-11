"""
랭킹(cross-sectional ranking) 기반 백테스트 엔진.

기존 BacktestEngine은 종목마다 독립적으로 "매수확률이 임계값을 넘으면 산다"
는 절대적 판단을 했습니다. 이 엔진은 대신, 정해진 주기(리밸런싱)마다
"전체 종목 중 지금 가장 유망한 상위 K개"를 골라 동일비중으로 보유합니다.

절대적 방향 예측(AUC)이 약해도, 종목 간 상대적 우열(랭킹)은 여전히 쓸모가
있는 경우가 많다는 아이디어입니다 (실제 퀀트펀드들이 널리 쓰는 접근).

주의: 이 엔진도 backtest_engine.py와 같은 단순화를 공유합니다 - 당일
종가로 신호를 만들고 같은 날 종가로 체결합니다.
"""
from __future__ import annotations

import pandas as pd

from src.backtest.portfolio import InsufficientCashError, Portfolio
from src.models.base_model import BaseClassifierModel, BaseRegressorModel
from src.utils.config_loader import Config
from src.utils.logger import get_logger


class RankingBacktestEngine:
    """정해진 주기마다 예상수익률 상위 K개 종목을 동일비중으로 보유합니다."""

    def __init__(
        self,
        classifier: BaseClassifierModel,
        regressor: BaseRegressorModel,
        feature_columns: list[str],
        portfolio: Portfolio | None = None,
        top_k: int | None = None,
        rebalance_interval_days: int | None = None,
        min_buy_proba: float | None = None,
        score_by: str | None = None,
    ):
        cfg = Config()
        self.classifier = classifier
        self.regressor = regressor
        self.feature_columns = feature_columns
        self.portfolio = portfolio or Portfolio()

        self.top_k = top_k if top_k is not None else cfg.get("ranking.top_k", 5)
        self.rebalance_interval_days = (
            rebalance_interval_days
            if rebalance_interval_days is not None
            else cfg.get("ranking.rebalance_interval_days", 20)
        )
        # 분류기는 순위의 1차 필터로만 사용 (이 확률 밑이면 아무리 예상수익률이
        # 높아도 후보에서 제외 - 분류기와 회귀기가 완전히 반대로 갈 때 대비)
        self.min_buy_proba = (
            min_buy_proba if min_buy_proba is not None else cfg.get("ranking.min_buy_proba", 0.5)
        )

        # 순위를 매기는 기준: "regressor"(예상수익률), "classifier"(상승확률),
        # "combined"(둘의 평균 순위). 회귀모델이 분류모델보다 테스트 성능이
        # 훨씬 나쁘게 나온 적이 있어서, 상황에 따라 바꿔볼 수 있게 만들었습니다.
        self.score_by = score_by if score_by is not None else cfg.get("ranking.score_by", "regressor")
        if self.score_by not in ("regressor", "classifier", "combined"):
            raise ValueError(f"ranking.score_by는 regressor/classifier/combined만 가능합니다: {self.score_by}")

        self.logger = get_logger(self.__class__.__name__)

    def run(self, data: dict[str, pd.DataFrame]) -> Portfolio:
        self._validate_input(data)
        all_dates = sorted(set().union(*[df.index for df in data.values()]))

        self.logger.info(
            f"랭킹 백테스트 시작: {len(data)}개 종목, top_k={self.top_k}, "
            f"리밸런싱 주기={self.rebalance_interval_days}일, "
            f"{all_dates[0].date()}~{all_dates[-1].date()} ({len(all_dates)}거래일)"
        )

        n_rebalances = 0
        for i, date in enumerate(all_dates):
            current_prices = self._get_current_prices(data, date)

            if i % self.rebalance_interval_days == 0:
                target_symbols = self._select_top_k(data, date)
                self._rebalance_to_target(date, target_symbols, current_prices)
                n_rebalances += 1

            self.portfolio.record_snapshot(date, current_prices)

        self.logger.info(
            f"랭킹 백테스트 종료 ({n_rebalances}회 리밸런싱). "
            f"최종 자산: {self.portfolio.total_equity(current_prices):,.0f} "
            f"(초기자본 {self.portfolio.initial_cash:,.0f})"
        )
        return self.portfolio

    def _select_top_k(self, data: dict[str, pd.DataFrame], date: pd.Timestamp) -> list[str]:
        """이 날짜에 데이터가 있는 종목들을 score_by 기준으로 평가해서 상위 K개를 뽑습니다."""
        candidates: dict[str, dict[str, float]] = {}
        for symbol, df in data.items():
            if date not in df.index:
                continue
            row = df.loc[[date], self.feature_columns]
            buy_proba = float(self.classifier.predict_proba(row)[0])
            if buy_proba < self.min_buy_proba:
                continue
            expected_return = float(self.regressor.predict(row)[0])
            # 회귀모델은 순위 산출에 안 쓰더라도, "예상수익률이 음수인 종목은
            # 애초에 후보에서 제외"하는 안전장치로는 항상 적용합니다.
            if expected_return <= 0:
                continue
            candidates[symbol] = {"proba": buy_proba, "expected_return": expected_return}

        if not candidates:
            return []

        if self.score_by == "regressor":
            scores = {s: v["expected_return"] for s, v in candidates.items()}
        elif self.score_by == "classifier":
            scores = {s: v["proba"] for s, v in candidates.items()}
        else:  # "combined": 두 점수를 각각 백분위 순위로 바꾼 뒤 평균
            proba_rank = pd.Series({s: v["proba"] for s, v in candidates.items()}).rank(pct=True)
            return_rank = pd.Series({s: v["expected_return"] for s, v in candidates.items()}).rank(pct=True)
            scores = ((proba_rank + return_rank) / 2).to_dict()

        ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
        return [symbol for symbol, _ in ranked[: self.top_k]]

    def _rebalance_to_target(
        self, date: pd.Timestamp, target_symbols: list[str], current_prices: dict[str, float]
    ) -> None:
        # 1) 목표에서 빠진 종목은 전량 매도
        for symbol in list(self.portfolio.positions.keys()):
            if symbol not in target_symbols and symbol in current_prices:
                shares = self.portfolio.positions[symbol].shares
                self.portfolio.sell(date, symbol, current_prices[symbol], shares)

        if not target_symbols:
            return

        # 2) 목표 종목 중 아직 없는 것들을 동일비중으로 매수
        # (이미 보유 중인 종목은 그대로 유지 - 매번 전량 재조정하지 않아 거래비용 절감)
        target_value_per_symbol = self.portfolio.total_equity(current_prices) / len(target_symbols)

        for symbol in target_symbols:
            if symbol in self.portfolio.positions or symbol not in current_prices:
                continue
            price = current_prices[symbol]
            budget = min(target_value_per_symbol, self.portfolio.cash)
            shares = int(budget // price)
            if shares <= 0:
                continue
            try:
                self.portfolio.buy(date, symbol, price, shares)
            except InsufficientCashError as e:
                self.logger.debug(f"리밸런싱 매수 실패(현금부족): {e}")

    @staticmethod
    def _get_current_prices(data: dict[str, pd.DataFrame], date: pd.Timestamp) -> dict[str, float]:
        return {symbol: df.loc[date, "close"] for symbol, df in data.items() if date in df.index}

    def _validate_input(self, data: dict[str, pd.DataFrame]) -> None:
        if not data:
            raise ValueError("data가 비어있습니다.")
        for symbol, df in data.items():
            missing = set(self.feature_columns) - set(df.columns)
            if missing:
                raise ValueError(f"{symbol} 데이터에 피처 컬럼이 없습니다: {missing}")
            if "close" not in df.columns:
                raise ValueError(f"{symbol} 데이터에 'close' 컬럼이 없습니다.")
