"""
백테스트 시뮬레이션 엔진 — 과거 데이터를 하루씩 재생하며 Portfolio를 갱신합니다.

중요한 단순화 가정 (실전 이관 전 반드시 인지할 것):
  이 엔진은 "당일 종가 기준 피처로 신호를 만들고, 같은 날 종가로 체결"합니다.
  실제로는 종가가 확정된 후에는 그날 매매가 불가능하므로, 더 현실적인
  백테스트를 원하면 신호는 t일 종가로 만들되 체결은 t+1일 시가로 하는 방식
  으로 바꿔야 합니다. 지금은 파이프라인 검증을 위한 단순화 버전입니다.

이 엔진은 이미 학습이 끝난(fit 완료) 분류기/회귀기를 받아서 사용합니다.
학습 자체는 이 클래스의 책임이 아닙니다 (단일 책임 원칙) — 워크포워드
학습/평가 스크립트에서 이 엔진을 fold별로 호출하는 형태로 조합합니다.
"""
from __future__ import annotations

import pandas as pd

from src.backtest.portfolio import (
    InsufficientCashError,
    InsufficientSharesError,
    Portfolio,
)
from src.models.base_model import BaseClassifierModel, BaseRegressorModel
from src.utils.config_loader import Config
from src.utils.logger import get_logger


class BacktestEngine:
    """여러 종목에 대해 분류+회귀 모델 신호로 매매를 시뮬레이션합니다."""

    def __init__(
        self,
        classifier: BaseClassifierModel,
        regressor: BaseRegressorModel,
        feature_columns: list[str],
        portfolio: Portfolio | None = None,
        buy_threshold: float | None = None,
        sell_threshold: float | None = None,
        position_size_pct: float | None = None,
    ):
        cfg = Config()
        self.classifier = classifier
        self.regressor = regressor
        self.feature_columns = feature_columns
        self.portfolio = portfolio or Portfolio()

        self.buy_threshold = buy_threshold if buy_threshold is not None else cfg.get("backtest.signal_buy_threshold", 0.55)
        self.sell_threshold = sell_threshold if sell_threshold is not None else cfg.get("backtest.signal_sell_threshold", 0.45)
        self.position_size_pct = position_size_pct if position_size_pct is not None else cfg.get("backtest.position_size_pct", 0.2)

        self.logger = get_logger(self.__class__.__name__)

    def run(self, data: dict[str, pd.DataFrame]) -> Portfolio:
        """여러 종목의 데이터를 시간순으로 재생하며 시뮬레이션합니다.

        Args:
            data: {symbol: DataFrame}. 각 DataFrame은 feature_columns와
                  'close' 컬럼을 포함해야 하고, 인덱스는 DatetimeIndex.
                  (TechnicalFeatureEngineer + TargetLabeler를 거친 결과물)
        """
        self._validate_input(data)

        all_dates = sorted(set().union(*[df.index for df in data.values()]))
        self.logger.info(
            f"백테스트 시작: {len(data)}개 종목, "
            f"{all_dates[0].date()} ~ {all_dates[-1].date()} ({len(all_dates)}거래일)"
        )

        for date in all_dates:
            current_prices = self._get_current_prices(data, date)

            for symbol, df in data.items():
                if date not in df.index:
                    continue
                self._process_symbol_on_date(symbol, df, date, current_prices)

            self.portfolio.record_snapshot(date, current_prices)

        self.logger.info(
            f"백테스트 종료. 최종 자산: {self.portfolio.total_equity(current_prices):,.0f} "
            f"(초기자본 {self.portfolio.initial_cash:,.0f})"
        )
        return self.portfolio

    def _process_symbol_on_date(
        self,
        symbol: str,
        df: pd.DataFrame,
        date: pd.Timestamp,
        current_prices: dict[str, float],
    ) -> None:
        row = df.loc[[date], self.feature_columns]
        price = df.loc[date, "close"]

        buy_proba = float(self.classifier.predict_proba(row)[0])
        expected_return = float(self.regressor.predict(row)[0])

        holding = symbol in self.portfolio.positions

        if not holding and buy_proba >= self.buy_threshold:
            self._try_buy(symbol, date, price, buy_proba, expected_return, current_prices)
        elif holding and buy_proba < self.sell_threshold:
            self._try_sell(symbol, date, price)

    def _try_buy(
        self,
        symbol: str,
        date: pd.Timestamp,
        price: float,
        buy_proba: float,
        expected_return: float,
        current_prices: dict[str, float],
    ) -> None:
        # 회귀 모델의 예상수익률이 음수면(분류기와 의견 불일치) 신뢰도가 낮다고 보고 매수 보류
        if expected_return <= 0:
            self.logger.debug(
                f"{date.date()} {symbol}: 분류기는 매수신호({buy_proba:.2f})지만 "
                f"회귀기 예상수익률이 음수({expected_return:.4f})라 보류"
            )
            return

        # 전체 포트폴리오 기준 평가액으로 예산을 계산해야 정확합니다.
        # (매수하려는 종목 가격만 넘기면 이미 보유 중인 다른 종목의 평가가 불가능해집니다)
        budget = self.portfolio.total_equity(current_prices) * self.position_size_pct
        budget = min(budget, self.portfolio.cash)
        shares = int(budget // price)

        if shares <= 0:
            return

        try:
            self.portfolio.buy(date, symbol, price, shares)
        except InsufficientCashError as e:
            self.logger.debug(f"매수 실패(현금부족): {e}")

    def _try_sell(self, symbol: str, date: pd.Timestamp, price: float) -> None:
        shares = self.portfolio.positions[symbol].shares
        try:
            self.portfolio.sell(date, symbol, price, shares)
        except InsufficientSharesError as e:
            self.logger.warning(f"매도 실패(수량부족, 버그 의심): {e}")

    @staticmethod
    def _get_current_prices(data: dict[str, pd.DataFrame], date: pd.Timestamp) -> dict[str, float]:
        prices = {}
        for symbol, df in data.items():
            if date in df.index:
                prices[symbol] = df.loc[date, "close"]
        return prices

    def _validate_input(self, data: dict[str, pd.DataFrame]) -> None:
        if not data:
            raise ValueError("data가 비어있습니다.")
        for symbol, df in data.items():
            missing = set(self.feature_columns) - set(df.columns)
            if missing:
                raise ValueError(f"{symbol} 데이터에 피처 컬럼이 없습니다: {missing}")
            if "close" not in df.columns:
                raise ValueError(f"{symbol} 데이터에 'close' 컬럼이 없습니다.")
