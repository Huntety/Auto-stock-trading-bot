from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True, slots=True)
class ModelPolicy:
    seed: int = 42
    rounds: int = 100
    learning_rate: float = 0.05
    num_leaves: int = 15
    min_leaf: int = 10
    min_train_days: int = 20
    min_test_days: int = 5
    holdout_fraction: float = 0.2
    rank_horizon: int = 5
    regime_horizon: int = 5
    regime_threshold: float = 0.01
    high_volatility: float = 0.25
    logistic_alpha: float = 1.0

    def __post_init__(self) -> None:
        if self.num_leaves < 2 or self.min_train_days < 3:
            raise ValueError("num_leaves는 2 이상, min_train_days는 3 이상이어야 합니다.")
        if not 0 < self.learning_rate <= 1 or not 0 < self.holdout_fraction <= 0.5:
            raise ValueError("learning_rate와 holdout_fraction의 범위를 확인하세요.")
        if not 0 < self.regime_threshold < 1:
            raise ValueError("regime_threshold는 0과 1 사이여야 합니다.")
        if self.high_volatility <= 0 or not isfinite(self.high_volatility):
            raise ValueError("high_volatility는 유한한 양수여야 합니다.")
        if self.logistic_alpha <= 0 or not isfinite(self.logistic_alpha):
            raise ValueError("logistic_alpha는 유한한 양수여야 합니다.")
