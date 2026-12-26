from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime
from typing import Any

import lightgbm as lgb
import numpy as np

from trading_system.application.model_training import (
    Split,
    StockSample,
    fit_matrix,
    lightgbm_settings,
    ranking_groups,
)
from trading_system.application.sequence_validation import CausalWindows
from trading_system.application.validation_metrics import (
    Metrics,
    Vector,
    rank_measures,
    regression_measures,
)
from trading_system.data.types import DataError
from trading_system.domain.market import DailyBar, Market
from trading_system.domain.models import ModelPolicy
from trading_system.domain.validation import Fold

RANK = "LightGBM LambdaRank"
RETURNS = "LightGBM Regressor"
MOMENTUM = "5일 모멘텀"
EQUAL = "동일 비중"
MEDIAN = "학습 중앙값"


def stock_cohorts(rows: Sequence[StockSample]) -> dict[date, list[StockSample]]:
    return {
        group[0].day: group
        for group in ranking_groups(rows)
        if all("return_5d" in row.values and row.benchmark_return is not None for row in group)
        and len({(row.entry_day, row.exit_day) for row in group}) == 1
    }


def stocks_for_fold(
    fold: Fold,
    cohorts: Mapping[date, list[StockSample]],
    models: ModelPolicy,
    top_k: int,
    indices: Mapping[Market, Mapping[date, DailyBar]],
    as_of: datetime,
    ablated: frozenset[str],
    *,
    windows: CausalWindows | None = None,
    keep_scores: bool = True,
) -> tuple[Metrics, dict[str, list[str]], dict[str, dict[date, dict[str, float]]]]:
    train = [row for day in fold.train for row in cohorts[day]]
    test = [row for day in fold.test for row in cohorts[day]]
    groups = [len(cohorts[day]) for day in fold.train]
    features, rank, returns = estimate(train, test, groups, models)
    feature_sets = {"전체": features}
    variants = {RANK: rank, RETURNS: returns}
    advanced = windows.predict(train, test, features, models.seed) if windows else {}
    variants.update(advanced)
    feature_sets.update({name: features for name in advanced})
    if ablated:
        without = [
            replace(
                row,
                values={name: value for name, value in row.values.items() if name not in ablated},
            )
            for row in train + test
        ]
        names, reduced_rank, reduced_returns = estimate(
            without[: len(train)], without[len(train) :], groups, models
        )
        variants |= {f"{RANK} (특징 제외)": reduced_rank, f"{RETURNS} (특징 제외)": reduced_returns}
        feature_sets["특징 제외"] = names
    metrics = Metrics()
    index_scores: dict[str, dict[date, dict[str, float]]] = {name: {} for name in variants}
    index_scores[MOMENTUM] = {}
    index_scores[EQUAL] = {}
    offset = 0
    baseline = float(np.median([row.target for row in train]))
    reg_models = {name for name in variants if name.startswith(RETURNS)} | advanced.keys()
    for day in fold.test:
        cohort = cohorts[day]
        end = offset + len(cohort)
        absolute = np.array([row.target for row in cohort])
        alpha = np.array(
            [
                row.target - float(row.benchmark_return)
                for row in cohort
                if row.benchmark_return is not None
            ]
        )
        grades = np.array([row.grade for row in cohort], dtype=np.int_)
        momentum = np.array([row.values["return_5d"] for row in cohort], dtype=np.float64)
        scores = {label: predicted[offset:end] for label, predicted in variants.items()}
        scores[MOMENTUM] = momentum
        for label, prediction in scores.items():
            rank_measures(metrics, label, prediction, absolute, alpha, grades, top_k)
            if label in reg_models:
                regression_measures(metrics, label, prediction, absolute)
        regression_measures(metrics, MEDIAN, np.full(len(cohort), baseline), absolute)
        metrics.add(EQUAL, "평균 선행수익률", float(absolute.mean()), len(cohort))
        metrics.add(EQUAL, "평균 시장초과수익률", float(alpha.mean()), len(cohort))
        if keep_scores:
            for label, prediction in {**scores, EQUAL: np.zeros(len(cohort))}.items():
                index_scores[label][day] = {
                    row.symbol: float(value) for row, value in zip(cohort, prediction, strict=True)
                }
        entry, exit_day = cohort[0].entry_day, cohort[0].exit_day
        for market, series in indices.items():
            first, last = series.get(entry), series.get(exit_day)
            if (
                first is not None
                and last is not None
                and (max(first.collected_at, last.collected_at) <= as_of)
            ):
                metrics.add(market.value, "평균 선행수익률", float(last.open / first.open - 1), 1)
        offset = end
    return metrics, feature_sets, index_scores


def estimate(
    train: list[StockSample],
    test: list[StockSample],
    groups: list[int],
    models: ModelPolicy,
) -> tuple[list[str], Vector, Vector]:
    if not all(row.values for row in train):
        raise DataError("제외 후 학습 종목에 남는 특징이 없습니다.")
    names, fit, evaluate = fit_matrix(Split(train, test, test[0].day, 0))
    parameters: dict[str, Any] = lightgbm_settings(models)
    ranker = lgb.LGBMRanker(objective="lambdarank", label_gain=[0, 1, 3, 7, 15], **parameters)
    ranker.fit(fit, [row.grade for row in train], group=groups)
    regressor = lgb.LGBMRegressor(objective="regression", **parameters)
    regressor.fit(fit, [row.target for row in train])
    return (
        names,
        np.asarray(ranker.booster_.predict(evaluate, num_threads=1), dtype=np.float64),
        np.asarray(regressor.booster_.predict(evaluate, num_threads=1), dtype=np.float64),
    )
