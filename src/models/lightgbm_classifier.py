"""LightGBM 기반 분류 모델 — 상승/하락 신호 판단용."""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.models.base_model import BaseClassifierModel
from src.utils.config_loader import Config


class LightGBMClassifierModel(BaseClassifierModel):
    """LightGBM으로 상승(1)/하락(0) 확률을 예측합니다.

    트리 기반 모델을 쓰는 이유: 적은 데이터에서도 안정적이고,
    feature_importance로 해석 가능하며, 시계열 딥러닝 대비
    비정상성(non-stationarity)에 상대적으로 덜 취약합니다.
    """

    def __init__(self, **params):
        super().__init__()
        cfg = Config()
        default_params = cfg.get("model.lightgbm_classifier", {})
        self.params = {**default_params, **params}

    def fit(self, X: pd.DataFrame, y: pd.Series) -> "LightGBMClassifierModel":
        try:
            from lightgbm import LGBMClassifier
        except ImportError as e:
            raise ImportError(
                "lightgbm이 설치되어 있지 않습니다. 'pip install lightgbm' 로 설치하세요."
            ) from e

        self.feature_names_ = list(X.columns)
        self.model = LGBMClassifier(**self.params, verbosity=-1)
        self.model.fit(X, y)
        self.is_fitted_ = True

        self.logger.info(
            f"학습 완료: {len(X)} samples, {len(self.feature_names_)} features, "
            f"양성비율={y.mean():.1%}"
        )
        return self

    def predict_proba(self, X: pd.DataFrame) -> np.ndarray:
        self._check_fitted()
        self._check_columns(X)
        # LGBMClassifier.predict_proba는 [P(class=0), P(class=1)] 형태 -> 상승 확률만 추출
        return self.model.predict_proba(X)[:, 1]

    def save(self, path: str) -> None:
        self._check_fitted()
        self._ensure_output_dir(path)
        import joblib

        joblib.dump({"model": self.model, "feature_names": self.feature_names_}, path)
        self.logger.info(f"모델 저장 완료: {path}")

    def load(self, path: str) -> "LightGBMClassifierModel":
        import joblib

        obj = joblib.load(path)
        self.model = obj["model"]
        self.feature_names_ = obj["feature_names"]
        self.is_fitted_ = True
        self.logger.info(f"모델 로드 완료: {path}")
        return self

    def _check_columns(self, X: pd.DataFrame) -> None:
        missing = set(self.feature_names_) - set(X.columns)
        if missing:
            raise ValueError(f"예측 입력에 학습 시 사용된 피처가 없습니다: {missing}")
