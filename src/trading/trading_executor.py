"""
실시간(모의투자/실전) 자동매매 실행기.

BacktestEngine과 매매 판단 로직(분류기 신호 + 회귀기 필터)은 동일하게
맞춰서, 백테스트에서 검증한 전략이 실전에서도 같은 방식으로 작동하도록
합니다. 차이는 "과거 데이터 재생"이 아니라 "매 사이클마다 최신 데이터를
새로 수집해서 판단"한다는 점뿐입니다.

주의: 이미 학습이 끝난(fit 완료) 분류기/회귀기를 받아서 사용합니다.
학습/재학습 스케줄링은 이 클래스의 책임이 아닙니다.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from src.data_collector.base_collector import BaseDataCollector
from src.features.base_feature import BaseFeatureEngineer
from src.models.base_model import BaseClassifierModel, BaseRegressorModel
from src.trading.base_broker import BaseBroker
from src.utils.config_loader import Config
from src.utils.logger import get_logger


class TradingExecutor:
    """분류+회귀 모델의 신호에 따라 실제(또는 모의) 주문을 실행합니다."""

    def __init__(
        self,
        classifier: BaseClassifierModel,
        regressor: BaseRegressorModel,
        feature_engineer: BaseFeatureEngineer,
        data_collector: BaseDataCollector,
        broker: BaseBroker,
        tickers: list[str],
        feature_columns: list[str],
        buy_threshold: float | None = None,
        sell_threshold: float | None = None,
        position_size_pct: float | None = None,
        lookback_days: int = 250,
        local_positions_path: str | None = None,
    ):
        cfg = Config()
        self.classifier = classifier
        self.regressor = regressor
        self.feature_engineer = feature_engineer
        self.data_collector = data_collector
        self.broker = broker
        self.tickers = tickers
        self.feature_columns = feature_columns

        self.buy_threshold = buy_threshold if buy_threshold is not None else cfg.get("backtest.signal_buy_threshold", 0.55)
        self.sell_threshold = sell_threshold if sell_threshold is not None else cfg.get("backtest.signal_sell_threshold", 0.45)
        self.position_size_pct = position_size_pct if position_size_pct is not None else cfg.get("backtest.position_size_pct", 0.2)
        self.lookback_days = lookback_days

        self.logger = get_logger(self.__class__.__name__)

        # 브로커 잔고조회가 지연되거나(특히 모의투자 서버) 일시적으로 새로 산
        # 종목을 반영하지 못하는 경우가 있어서, "우리가 직접 산 종목" 기록을
        # 파일로 별도 보관합니다. holding 판단 시 브로커 잔고와 이 기록을
        # OR로 합쳐서, 잔고 반영이 늦어도 절대 중복매수하지 않게 막습니다.
        # (실제로 겪은 사고: 잔고 반영 지연으로 같은 종목을 8분간 5번 중복매수)
        self._local_positions_path = Path(
            local_positions_path or cfg.get("trading.local_positions_path", "data/bot_positions.json")
        )
        # 브로커가 끝까지 확인을 못 해줘도 이 시간(기본 24시간)이 지나면 로컬
        # 기록을 만료시켜서, "실제로는 사용자가 수동 매도했는데 봇만 영원히
        # 보유 중이라 착각해서 재매수를 못 하는" 반대쪽 부작용을 방지합니다.
        self._local_position_max_age_hours = cfg.get("trading.local_position_max_age_hours", 24)
        self._local_positions = self._load_local_positions()

    def _load_local_positions(self) -> dict[str, float]:
        """이전 실행에서 남긴 로컬 매수기록을 불러옵니다 (프로세스 재시작에도 유지)."""
        if not self._local_positions_path.exists():
            return {}
        try:
            with open(self._local_positions_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            self.logger.warning(f"로컬 매수기록 파일을 읽지 못해 빈 상태로 시작합니다: {e}")
            return {}

    def _save_local_positions(self) -> None:
        self._local_positions_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self._local_positions_path, "w", encoding="utf-8") as f:
            json.dump(self._local_positions, f, ensure_ascii=False, indent=2)

    def _check_local_position(self, ticker: str) -> bool:
        """로컬 매수기록이 있고, 아직 만료(local_position_max_age_hours)되지
        않았으면 True를 반환합니다. 만료됐으면 기록을 지우고 False를 반환해서
        브로커 판단으로 복귀시킵니다 (사용자가 수동 매도했을 가능성 등을 대비).
        """
        record = self._local_positions.get(ticker)
        if record is None:
            return False

        recorded_at = datetime.fromisoformat(record["recorded_at"])
        age_hours = (datetime.now() - recorded_at).total_seconds() / 3600

        if age_hours >= self._local_position_max_age_hours:
            self.logger.warning(
                f"{ticker}: 로컬 매수기록이 {age_hours:.1f}시간 지나도 브로커 잔고에서 "
                f"확인되지 않아 만료 처리합니다 (브로커 판단으로 복귀)."
            )
            del self._local_positions[ticker]
            self._save_local_positions()
            return False

        return True

    def run_once(self) -> list[dict] | None:
        """한 번의 판단 사이클을 실행합니다 (모든 티커 순회 -> 매매 결정 -> 주문).

        스케줄러(cron, APScheduler 등)에서 주기적으로 이 메서드만 호출해도
        되도록 단일 사이클 단위로 설계했습니다.

        Returns:
            장이 열려있으면 이번 사이클 결정 요약 리스트(내릴 결정이 없으면 빈 리스트),
            장이 닫혀있으면 None. (run_loop이 이 None 여부로 장 상태를 판단하므로
            is_market_open()을 매 사이클 두 번 호출하지 않아도 됩니다.)
        """
        if not self.broker.is_market_open():
            self.logger.info("현재 장이 닫혀있어 이번 사이클은 건너뜁니다.")
            return None

        decisions = []
        current_positions = self.broker.get_positions()

        for ticker in self.tickers:
            try:
                decision = self._process_ticker(ticker, current_positions)
                if decision:
                    decisions.append(decision)
            except Exception as e:
                # 한 종목에서 에러가 나도 나머지 종목 처리는 계속되어야 함
                self.logger.error(f"{ticker} 처리 중 오류 발생: {e}", exc_info=True)

        return decisions

    def _process_ticker(self, ticker: str, current_positions: dict[str, float]) -> dict | None:
        end_date = datetime.now().strftime("%Y-%m-%d")
        start_date = (datetime.now() - timedelta(days=self.lookback_days)).strftime("%Y-%m-%d")

        raw_df = self.data_collector.fetch_with_cache(
            ticker, start_date, end_date, force_refresh=True
        )
        feat_df = self.feature_engineer.transform(raw_df)

        if feat_df.empty:
            self.logger.warning(f"{ticker}: 피처 계산 후 데이터가 없습니다 (lookback 기간을 늘려보세요).")
            return None

        latest_row = feat_df.iloc[[-1]][self.feature_columns]
        latest_date = feat_df.index[-1]

        buy_proba = float(self.classifier.predict_proba(latest_row)[0])
        expected_return = float(self.regressor.predict(latest_row)[0])

        broker_holding = ticker in current_positions and current_positions[ticker] > 0
        locally_recorded = self._check_local_position(ticker)

        if broker_holding and ticker in self._local_positions:
            # 브로커 잔고가 이제 확인됐으니 로컬 기록(임시 표시)은 정리
            del self._local_positions[ticker]
            self._save_local_positions()
        elif locally_recorded and not broker_holding:
            self.logger.warning(
                f"{ticker}: 브로커 잔고에는 없지만 로컬 기록상 매수한 상태입니다 "
                f"(잔고 반영 지연 중일 수 있음) - 중복매수 방지를 위해 보유 중으로 간주합니다."
            )

        holding = broker_holding or locally_recorded
        price = self.broker.get_current_price(ticker)

        action = "hold"
        order_result = None

        if not holding and buy_proba >= self.buy_threshold and expected_return > 0:
            shares = self._calc_buy_shares(price)
            if shares > 0:
                order_result = self.broker.place_market_order(ticker, "buy", shares)
                action = "buy"
                # 브로커 잔고 반영을 기다리지 않고 즉시 로컬에 기록해서,
                # 다음 사이클에서 같은 종목을 또 사지 않도록 막습니다.
                self._local_positions[ticker] = {
                    "shares": shares,
                    "recorded_at": datetime.now().isoformat(),
                }
                self._save_local_positions()
        elif holding and buy_proba < self.sell_threshold:
            shares = current_positions.get(ticker) or self._local_positions.get(ticker, {}).get("shares")
            order_result = self.broker.place_market_order(ticker, "sell", shares)
            action = "sell"
            self._local_positions.pop(ticker, None)
            self._save_local_positions()

        self.logger.info(
            f"[{latest_date.date()}] {ticker}: proba={buy_proba:.3f}, "
            f"expected_return={expected_return:.4f}, holding={holding} -> action={action}"
        )

        return {
            "date": latest_date,
            "ticker": ticker,
            "buy_proba": buy_proba,
            "expected_return": expected_return,
            "action": action,
            "order": order_result,
        }

    def _calc_buy_shares(self, price: float) -> int:
        equity = self.broker.get_total_equity()
        cash = self.broker.get_cash()
        budget = min(equity * self.position_size_pct, cash)
        return int(budget // price)

    def run_loop(
        self,
        interval_sec: int | None = None,
        closed_market_interval_sec: int | None = None,
        max_iterations: int | None = None,
    ) -> None:
        """주기적으로 run_once()를 반복 실행합니다.

        장이 열려있을 때와 닫혀있을 때 대기 시간을 다르게 둡니다 — 장중에는
        interval_sec 간격으로 판단하고, 장 마감 중에는 훨씬 긴
        closed_market_interval_sec 간격으로 "조용히" 대기하다가 장이 열리면
        자동으로 다시 정상 주기로 돌아옵니다 (로그 스팸과 불필요한 API 호출
        방지). Ctrl+C 전까지는 종료하지 않고 계속 대기/재개를 반복합니다.

        Args:
            interval_sec: 장중일 때 사이클 간 대기 시간(초). None이면 config의
                          trading.order_check_interval_sec을 사용.
            closed_market_interval_sec: 장 마감일 때 대기 시간(초). None이면
                          config의 trading.closed_market_check_interval_sec을 사용.
            max_iterations: 테스트/디버깅용 반복 횟수 제한. None이면 무한 반복.
        """
        cfg = Config()
        interval_sec = interval_sec if interval_sec is not None else cfg.get(
            "trading.order_check_interval_sec", 30
        )
        closed_market_interval_sec = closed_market_interval_sec if closed_market_interval_sec is not None else cfg.get(
            "trading.closed_market_check_interval_sec", 300
        )

        self.logger.info(
            f"자동매매 루프 시작 (모드: {'모의투자' if self.broker.paper else '⚠️실전투자'}, "
            f"대상: {self.tickers}, 장중주기: {interval_sec}초, 장마감대기: {closed_market_interval_sec}초)"
        )

        iteration = 0
        try:
            while max_iterations is None or iteration < max_iterations:
                decisions = self.run_once()  # None이면 장마감 (내부에서 이미 로그 남김)
                if decisions is None:
                    self.logger.info(f"{closed_market_interval_sec}초 후 다시 확인합니다.")
                    sleep_sec = closed_market_interval_sec
                else:
                    sleep_sec = interval_sec

                iteration += 1
                time.sleep(sleep_sec)
        except KeyboardInterrupt:
            self.logger.info("사용자에 의해 자동매매 루프가 중단되었습니다.")
