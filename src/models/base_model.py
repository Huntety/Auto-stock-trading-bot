"""
모델 계층의 추상 베이스 클래스들.

계층 구조:
    BaseModel (ABC)              — fit/save/load/feature_importance 공통
    ├── BaseClassifierModel(ABC) — predict_proba() 추가 (상승 확률 0~1)
    └── BaseRegressorModel(ABC)  — predict() 추가 (예상 수익률 float)

분류 모델은 매수/매도 "신호" 판단에, 회귀 모델은 신호가 났을 때
"포지션 크기"를 정하는 데 쓰입니다 (backtest/trading 계층에서 결합).

새 모델(예: gated_fusion)을 추가할 때는 이 인터페이스만 지키면
model_factory.py 등록 한 줄 추가로 나머지 코드 수정 없이 교체 가능합니다.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from src.utils.logger import get_logger


class BaseModel(ABC):
    """분류/회귀 모델 공통 인터페이스."""

    def __init__(self, **kwargs):
        self.logger = get_logger(self.__class__.__name__)
        self.model = None  # 실제 학습된 모델 객체 (하위 클래스가 채움)
        self.feature_names_: list[str] = []
        self.is_fitted_: bool = False

    @abstractmethod
    def fit(self, X: pd.DataFrame, y: pd.Series) -> "BaseModel":
        """모델을 학습시킵니다. 체이닝을 위해 self를 반환합니다."""
        raise NotImplementedError

    @abstractmethod
    def save(self, path: str) -> None:
        raise NotImplementedError

    @abstractmethod
    def load(self, path: str) -> "BaseModel":
        raise NotImplementedError

    def feature_importance(self) -> pd.Series:
        """피처 중요도를 반환합니다 (해석 가능성 확보용).

        트리 기반 모델은 기본 구현으로 충분하지만, 다른 모델 타입은
        하위 클래스에서 오버라이드할 수 있습니다.
        """
        self._check_fitted()
        if not hasattr(self.model, "feature_importances_"):
            raise NotImplementedError(
                f"{self.__class__.__name__}은 feature_importance를 지원하지 않습니다."
            )
        return pd.Series(
            self.model.feature_importances_, index=self.feature_names_
        ).sort_values(ascending=False)

    def _check_fitted(self) -> None:
        if not self.is_fitted_:
            raise RuntimeError(
                f"{self.__class__.__name__}이 아직 학습되지 않았습니다. fit()을 먼저 호출하세요."
            )

    def _ensure_output_dir(self, path: str) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)


class BaseClassifierModel(BaseModel):
    """상승/하락 신호 분류 모델의 인터페이스.

    predict_proba가 핵심입니다 — 단순 0/1이 아니라 확률을 반환해야
    backtest/trading 계층에서 신뢰도 기반 포지션 조절이 가능합니다.
    """

    @abstractmethod
    def predict_proba(self, X: pd.DataFrame) -> np.ndarray:
        """상승(class=1) 확률을 반환합니다. shape: (n_samples,)"""
        raise NotImplementedError

    def predict(self, X: pd.DataFrame, threshold: float = 0.5) -> np.ndarray:
        """확률을 threshold 기준으로 이진 분류합니다. 기본 구현 제공."""
        proba = self.predict_proba(X)
        return (proba >= threshold).astype(int)


class BaseRegressorModel(BaseModel):
    """예상 수익률(포지션 사이즈 결정용) 회귀 모델의 인터페이스."""

    @abstractmethod
    def predict(self, X: pd.DataFrame) -> np.ndarray:
        """예상 수익률을 반환합니다 (예: 0.02 = +2%). shape: (n_samples,)"""
        raise NotImplementedError
