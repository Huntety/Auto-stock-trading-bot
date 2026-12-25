from datetime import date, datetime, time

import pytest
from model_fixtures import DAYS

from trading_system.application.validation_splits import validation_plan
from trading_system.data.types import KST, DataError
from trading_system.domain.validation import ValidationMethod, ValidationPolicy

SIGNAL = time(18)


def outcomes() -> dict[date, datetime]:
    return {
        day: datetime.combine(DAYS[index + 3], time(16), KST) for index, day in enumerate(DAYS[:55])
    }


def test_walk_forward_keeps_label_known_before_test_and_reserves_holdout() -> None:
    times = outcomes()
    times[DAYS[1]] = datetime.combine(DAYS[51], time(12), KST)
    policy = ValidationPolicy(min_train=10, test_days=7, holdout_days=5)
    plan = validation_plan(times, DAYS, SIGNAL, policy)
    assert len(plan.folds) > 3 and DAYS[1] in plan.boundary_excluded
    assert plan.holdout == tuple(DAYS[50:55])
    verified: set[date] = set()
    for fold in plan.folds:
        first = fold.test[0]
        cutoff = datetime.combine(first, SIGNAL, KST)
        assert not verified.intersection(fold.test)
        verified.update(fold.test)
        assert not (set(fold.train) | set(fold.test)).intersection(plan.holdout)
        assert all(
            day < first and times[day] < cutoff and times[day].date() < first for day in fold.train
        )
        assert set(fold.purged)
    assert max(verified) < plan.holdout[0]


def test_cv_purges_both_sides_and_embargo_uses_trading_calendar() -> None:
    times = outcomes()
    policy = ValidationPolicy(
        ValidationMethod.PURGED_CV, min_train=9, cv_folds=3, embargo_days=4, holdout_days=5
    )
    plan = validation_plan(times, DAYS, SIGNAL, policy)
    assert len(plan.folds) == 3
    first, middle, last = plan.folds
    for fold in plan.folds:
        assert not set(fold.train).intersection(fold.test)
        assert set(fold.train).isdisjoint(plan.holdout)
        assert all(
            times[day].date() < fold.test[0] or day > fold.test_through for day in fold.train
        )
        buffer = [day for day in DAYS if day > fold.test_through][:4]
        assert set(buffer).isdisjoint(fold.train)
        assert set(fold.embargo) <= set(buffer)
    assert any(day < middle.test[0] for day in middle.purged)
    assert any(day > middle.test[-1] for day in middle.purged)
    assert middle.embargo and all(day > first.test[-1] for day in first.train)
    assert all(day < last.test[0] for day in last.train)
    pre_excluded = set(plan.boundary_excluded)
    assert {day for fold in plan.folds for day in fold.test} == (
        set(times) - set(plan.holdout) - pre_excluded
    )


def test_final_holdout_has_same_reservation_and_excludes_boundary() -> None:
    policy = ValidationPolicy(ValidationMethod.HOLDOUT, min_train=10, holdout_days=5)
    plan = validation_plan(outcomes(), DAYS, SIGNAL, policy)
    (fold,) = plan.folds
    assert fold.test == plan.holdout
    assert set(fold.purged) == set(plan.boundary_excluded)
    assert set(fold.train).isdisjoint(fold.test)
    with pytest.raises(DataError, match="거래일이 부족"):
        validation_plan(outcomes(), DAYS, SIGNAL, ValidationPolicy(holdout_days=55))
