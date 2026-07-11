"""
워크포워드(walk-forward) 검증용 분할기.

일반적인 k-fold 교차검증은 미래 데이터로 과거를 예측하는 셈이 되어
시계열에서는 절대 쓰면 안 됩니다 (look-ahead bias). 이 클래스는
항상 "과거로 학습 -> 미래로 검증"이 되도록 시간순으로만 분할합니다.

예시 (n_splits=3, test_size_days=60):
    Split 1: [=====train=====][test]
    Split 2: [=======train=======][test]
    Split 3: [=========train=========][test]
(train 구간이 매 split마다 늘어나고, test 구간은 항상 그 다음 시점)
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from src.utils.config_loader import Config
from src.utils.logger import get_logger


@dataclass
class Split:
    """하나의 train/test 분할 결과."""

    train_index: pd.Index
    test_index: pd.Index
    split_number: int


class WalkForwardSplitter:
    """DatetimeIndex를 가진 DataFrame을 시간순으로 여러 번 분할합니다."""

    def __init__(self, n_splits: int | None = None, test_size_days: int | None = None):
        cfg = Config()
        self.n_splits = n_splits if n_splits is not None else cfg.get("model.train_test_split.n_splits", 5)
        self.test_size_days = (
            test_size_days
            if test_size_days is not None
            else cfg.get("model.train_test_split.test_size_days", 60)
        )
        self.logger = get_logger(self.__class__.__name__)

    def split(self, df: pd.DataFrame) -> list[Split]:
        """df를 시간순으로 n_splits개의 (train, test) 쌍으로 나눕니다."""
        if not isinstance(df.index, pd.DatetimeIndex):
            raise TypeError("워크포워드 분할은 DatetimeIndex가 필요합니다.")

        df_sorted = df.sort_index()
        n = len(df_sorted)
        total_test_len = self.test_size_days * self.n_splits

        if total_test_len >= n:
            raise ValueError(
                f"데이터가 부족합니다: 전체 {n}행인데 "
                f"n_splits({self.n_splits}) x test_size_days({self.test_size_days}) "
                f"= {total_test_len}행이 필요합니다. n_splits나 test_size_days를 줄이세요."
            )

        splits = []
        # 가장 오래된 test 구간부터 순서대로 (뒤에서부터 잘라내는 방식)
        for i in range(self.n_splits):
            test_end = n - (self.n_splits - 1 - i) * self.test_size_days
            test_start = test_end - self.test_size_days
            train_end = test_start

            train_index = df_sorted.index[:train_end]
            test_index = df_sorted.index[test_start:test_end]

            splits.append(Split(train_index=train_index, test_index=test_index, split_number=i + 1))

            self.logger.info(
                f"Split {i + 1}/{self.n_splits}: "
                f"train {train_index[0].date()}~{train_index[-1].date()} ({len(train_index)}행), "
                f"test {test_index[0].date()}~{test_index[-1].date()} ({len(test_index)}행)"
            )

        return splits
