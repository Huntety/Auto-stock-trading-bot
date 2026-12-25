from bisect import bisect_right
from collections.abc import Mapping, Sequence
from datetime import date, datetime, time

from trading_system.data.types import KST, DataError
from trading_system.domain.validation import (
    Fold,
    ValidationMethod,
    ValidationPlan,
    ValidationPolicy,
)


def validation_plan(
    outcomes: Mapping[date, datetime],
    calendar: Sequence[date],
    signal_time: time,
    policy: ValidationPolicy,
) -> ValidationPlan:
    # Each outcome includes the latest exit and public availability across the whole cohort.
    days = sorted(outcomes)
    observed = set(calendar)
    if any(day not in observed for day in days):
        raise DataError("라벨의 신호 거래일이 지수 달력에 없습니다.")
    if len(days) <= policy.holdout_days:
        raise DataError("검증과 최종 홀드아웃을 나눌 거래일이 부족합니다.")
    holdout = tuple(days[-policy.holdout_days :])
    development = tuple(days[: -policy.holdout_days])
    first_holdout = datetime.combine(holdout[0], signal_time, KST)
    safe_development = tuple(
        day
        for day in development
        if outcomes[day] < first_holdout and outcomes[day].astimezone(KST).date() < holdout[0]
    )
    boundary = tuple(sorted(set(development) - set(safe_development)))

    folds: tuple[Fold, ...]
    if policy.method is ValidationMethod.HOLDOUT:
        folds = (create_fold(development, holdout, outcomes, calendar, signal_time, policy),)
    elif policy.method is ValidationMethod.PURGED_CV:
        block, extra = divmod(len(safe_development), policy.cv_folds)
        if block < 1:
            raise DataError(
                "Purged CV의 검증 구간이 비어 있습니다. 거래일 또는 폴드 수를 확인하세요."
            )
        sizes = [block + int(index < extra) for index in range(policy.cv_folds)]
        result = []
        offset = 0
        for size in sizes:
            end = offset + size
            test = safe_development[offset:end]
            candidates = safe_development[:offset] + safe_development[end:]
            result.append(create_fold(candidates, test, outcomes, calendar, signal_time, policy))
            offset = end
        folds = tuple(result)
    else:
        result = []
        first = policy.min_train
        while first < len(safe_development):
            test = safe_development[first : first + policy.test_days]
            prefix = safe_development[:first]
            cutoff = datetime.combine(test[0], signal_time, KST)
            clean_days = sum(
                outcomes[day] < cutoff and outcomes[day].astimezone(KST).date() < test[0]
                for day in prefix
            )
            if clean_days >= policy.min_train:
                result.append(create_fold(prefix, test, outcomes, calendar, signal_time, policy))
                first += len(test)
            else:
                first += 1
        if not result:
            raise DataError("라벨 중첩 제거 후 워크포워드 폴드를 만들 학습 거래일이 부족합니다.")
        folds = tuple(result)
    return ValidationPlan(folds, holdout, boundary)


def create_fold(
    candidates: tuple[date, ...],
    test: tuple[date, ...],
    outcomes: Mapping[date, datetime],
    calendar: Sequence[date],
    signal_time: time,
    policy: ValidationPolicy,
) -> Fold:
    first = test[0]
    first_cutoff = datetime.combine(first, signal_time, KST)
    through = max(outcomes[day].astimezone(KST).date() for day in test)
    after = bisect_right(calendar, through)
    buffer = set(calendar[after : after + policy.embargo_days])
    train = []
    purged = []
    embargoed = []
    for day in candidates:
        overlaps = day <= through and (
            outcomes[day] >= first_cutoff or outcomes[day].astimezone(KST).date() >= first
        )
        if overlaps:
            purged.append(day)
        elif day in buffer:
            embargoed.append(day)
        else:
            train.append(day)
    if len(train) < policy.min_train:
        raise DataError(
            f"{first} 폴드의 중첩 제거 후 학습일 {len(train)}일 · 최소 {policy.min_train}일 필요"
        )
    return Fold(tuple(train), test, tuple(purged), tuple(embargoed), through)
