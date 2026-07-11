"""LightGBM 기반 회귀 모델 — 예상 수익률(포지션 사이즈 결정용)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.models.base_model import BaseRegressorModel
from src.utils.config_loader import Config


class LightGBMRegressorModel(BaseRegressorModel):
    """LightGBM으로 다음 horizon_days 뒤의 예상 수익률을 예측합니다.

    분류 모델이 "오를까 내릴까"를 판단한다면, 이 모델은 "얼마나 오를까"를
    예측해서 포지션 크기를 정하는 데 씁니다. 회귀는 분류보다 노이즈에
    더 민감하므로, 실전에서는 예측값 자체보다 예측값의 상대적 랭킹
    (다른 종목 대비 얼마나 유망한지)으로 활용하는 걸 권장합니다.
    """

    def __init__(self, **params):
        super().__init__()
        cfg = Config()
        default_params = cfg.get("model.lightgbm_regressor", {})
        self.params = {**default_params, **params}

    def fit(self, X: pd.DataFrame, y: pd.Series) -> "LightGBMRegressorModel":
        try:
            from lightgbm import LGBMRegressor
        except ImportError as e:
            raise ImportError(
                "lightgbm이 설치되어 있지 않습니다. 'pip install lightgbm' 로 설치하세요."
            ) from e

        self.feature_names_ = list(X.columns)
        self.model = LGBMRegressor(**self.params, verbosity=-1)
        self.model.fit(X, y)
        self.is_fitted_ = True

        self.logger.info(
            f"학습 완료: {len(X)} samples, {len(self.feature_names_)} features, "
            f"타겟 평균={y.mean():.4f}, 표준편차={y.std():.4f}"
        )
        return self

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        self._check_fitted()
        self._check_columns(X)
        return self.model.predict(X)

    def save(self, path: str) -> None:
        self._check_fitted()
        self._ensure_output_dir(path)
        import joblib

        joblib.dump({"model": self.model, "feature_names": self.feature_names_}, path)
        self.logger.info(f"모델 저장 완료: {path}")

    def load(self, path: str) -> "LightGBMRegressorModel":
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
