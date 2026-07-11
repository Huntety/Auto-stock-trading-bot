"""
모든 피처 엔지니어링 클래스가 상속받는 추상 베이스 클래스.

BaseDataCollector가 반환한 (open/high/low/close/volume) DataFrame을 입력받아,
피처 컬럼이 추가된 DataFrame을 반환하는 게 공통 인터페이스입니다.
이렇게 해두면 technical_features 외에 나중에 fundamental_features,
sentiment_features 등을 추가해도 models 계층은 영향받지 않습니다.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

import pandas as pd

from src.utils.logger import get_logger


class BaseFeatureEngineer(ABC):
    """피처 생성기의 공통 인터페이스."""

    def __init__(self):
        self.logger = get_logger(self.__class__.__name__)
        self.feature_names_: list[str] = []  # fit 이후 생성된 피처 컬럼명 기록

    @abstractmethod
    def transform(self, df: pd.DataFrame) -> pd.DataFrame:
        """원본 시세 DataFrame에 피처 컬럼을 추가해서 반환합니다.

        입력 df는 절대 in-place로 수정하지 않고 복사본을 반환해야 합니다
        (호출자가 원본을 재사용할 수 있어야 하므로).
        """
        raise NotImplementedError

    def _check_input_schema(self, df: pd.DataFrame) -> None:
        required = {"open", "high", "low", "close", "volume"}
        missing = required - set(df.columns)
        if missing:
            raise ValueError(
                f"입력 DataFrame에 필수 컬럼이 없습니다: {missing}. "
                f"BaseDataCollector.fetch_with_cache()의 출력을 그대로 넣어주세요."
            )
        if not isinstance(df.index, pd.DatetimeIndex):
            raise TypeError("인덱스는 반드시 DatetimeIndex여야 합니다.")
