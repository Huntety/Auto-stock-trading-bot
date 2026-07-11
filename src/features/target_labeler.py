"""
분류(상승/하락) 타겟과 회귀(수익률 크기) 타겟을 동시에 생성합니다.

models 계층에서 LightGBMClassifierModel은 target_class를,
LightGBMRegressorModel은 target_return을 각각 사용합니다.

주의(미래 정보 누출 방지): 타겟은 반드시 "미래" 값을 shift(-horizon)로
끌어와서 만듭니다. 이후 학습 시점에는 타겟이 NaN인 마지막 horizon_days
구간은 반드시 제거해야 합니다 (drop_last_rows=True가 기본값으로 처리).
"""
from __future__ import annotations

import pandas as pd

from src.utils.config_loader import Config
from src.utils.logger import get_logger


class TargetLabeler:
    """미래 수익률 기반으로 분류/회귀 타겟 컬럼을 추가합니다."""

    def __init__(
        self,
        horizon_days: int | None = None,
        classification_threshold: float | None = None,
    ):
        cfg = Config()
        self.horizon_days = horizon_days if horizon_days is not None else cfg.get("features.target.horizon_days", 1)
        self.classification_threshold = (
            classification_threshold
            if classification_threshold is not None
            else cfg.get("features.target.classification_threshold", 0.0)
        )
        self.logger = get_logger(self.__class__.__name__)

    def transform(self, df: pd.DataFrame, drop_last_rows: bool = True) -> pd.DataFrame:
        """df에 target_return(회귀)과 target_class(분류) 컬럼을 추가합니다.

        target_return: horizon_days 뒤 종가 기준 수익률 (예: 0.02 = +2%)
        target_class : target_return이 classification_threshold를 넘으면 1, 아니면 0
        """
        if "close" not in df.columns:
            raise ValueError("입력 DataFrame에 'close' 컬럼이 없습니다.")

        result = df.copy()

        future_close = result["close"].shift(-self.horizon_days)
        result["target_return"] = (future_close - result["close"]) / result["close"]
        result["target_class"] = (
            result["target_return"] > self.classification_threshold
        ).astype(int)

        if drop_last_rows:
            # 맨 마지막 horizon_days개 행은 미래 데이터가 없어서 타겟이 NaN
            before = len(result)
            result = result.dropna(subset=["target_return"])
            self.logger.info(
                f"타겟 라벨링 완료: {before - len(result)}개 행 제거 "
                f"(미래 데이터 부족, horizon={self.horizon_days}일)"
            )

        pos_ratio = result["target_class"].mean()
        self.logger.info(
            f"클래스 분포 - 상승(1): {pos_ratio:.1%}, 하락(0): {1 - pos_ratio:.1%}"
        )

        return result
