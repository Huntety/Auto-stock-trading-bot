from dataclasses import dataclass
from datetime import date
from enum import StrEnum


@dataclass(frozen=True, slots=True)
class AdvancedPolicy:
    window: int = 8
    width: int = 12
    epochs: int = 10

    def __post_init__(self) -> None:
        if not (3 <= self.window <= 30 and 4 <= self.width <= 24 and 1 <= self.epochs <= 40):
            raise ValueError("고급 모델의 시계열 길이, 은닉 크기 또는 반복 횟수 범위를 확인하세요.")


class ValidationMethod(StrEnum):
    WALK_FORWARD = "워크포워드"
    PURGED_CV = "Purged CV"
    HOLDOUT = "최종 홀드아웃"


class ValidationTask(StrEnum):
    STOCKS = "종목 순위·수익률"
    KOSPI = "KOSPI 시장 국면"
    KOSDAQ = "KOSDAQ 시장 국면"


@dataclass(frozen=True, slots=True)
class ValidationPolicy:
    method: ValidationMethod = ValidationMethod.WALK_FORWARD
    min_train: int = 20
    test_days: int = 10
    cv_folds: int = 4
    embargo_days: int = 5
    holdout_days: int = 10

    def __post_init__(self) -> None:
        if self.min_train < 3 or self.test_days < 1:
            raise ValueError("최소 학습 거래일은 3 이상, 검증 거래일은 1 이상이어야 합니다.")
        if not 2 <= self.cv_folds <= 10 or self.embargo_days < 0 or self.holdout_days < 1:
            raise ValueError("CV 폴드 2~10개, 엠바고 0일 이상, 홀드아웃 1일 이상으로 설정하세요.")


@dataclass(frozen=True, slots=True)
class Fold:
    train: tuple[date, ...]
    test: tuple[date, ...]
    purged: tuple[date, ...]
    embargo: tuple[date, ...]
    test_through: date


@dataclass(frozen=True, slots=True)
class ValidationPlan:
    folds: tuple[Fold, ...]
    holdout: tuple[date, ...]
    boundary_excluded: tuple[date, ...]
