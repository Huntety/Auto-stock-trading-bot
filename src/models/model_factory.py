"""
config.yaml의 model.classifier_type / model.regressor_type에 따라
알맞은 모델 인스턴스를 생성해주는 팩토리.

나중에 gated_fusion 등을 추가하려면 이 파일에 분기 하나만 추가하면 되고,
backtest/trading 계층은 BaseClassifierModel / BaseRegressorModel 타입으로만
다루므로 전혀 수정할 필요가 없습니다.
"""
from __future__ import annotations

from src.models.base_model import BaseClassifierModel, BaseRegressorModel
from src.utils.config_loader import Config


def get_classifier(model_type: str | None = None, **kwargs) -> BaseClassifierModel:
    cfg = Config()
    model_type = model_type if model_type is not None else cfg.get("model.classifier_type", "lightgbm")

    if model_type == "lightgbm":
        from src.models.lightgbm_classifier import LightGBMClassifierModel

        return LightGBMClassifierModel(**kwargs)

    raise ValueError(f"지원하지 않는 classifier_type입니다: {model_type}")


def get_regressor(model_type: str | None = None, **kwargs) -> BaseRegressorModel:
    cfg = Config()
    model_type = model_type if model_type is not None else cfg.get("model.regressor_type", "lightgbm")

    if model_type == "lightgbm":
        from src.models.lightgbm_regressor import LightGBMRegressorModel

        return LightGBMRegressorModel(**kwargs)

    raise ValueError(f"지원하지 않는 regressor_type입니다: {model_type}")
