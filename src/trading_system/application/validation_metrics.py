from collections import defaultdict
from dataclasses import asdict, dataclass
from math import sqrt
from statistics import fmean
from typing import Self

import numpy as np
from numpy.typing import NDArray
from scipy.stats import rankdata  # type: ignore[import-untyped]
from sklearn.metrics import ndcg_score  # type: ignore[import-untyped]

from trading_system.domain.validation import Fold

type Vector = NDArray[np.float64]


@dataclass(frozen=True, slots=True)
class Measure:
    model: str
    metric: str
    value: float
    days: int
    observations: int


class Metrics:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], list[tuple[float, int]]] = defaultdict(list)

    def add(self, model: str, metric: str, value: float, observations: int) -> None:
        self.values[model, metric].append((float(value), observations))

    def merge(self, other: Self) -> None:
        for key, values in other.values.items():
            self.values[key].extend(values)

    def summary(self) -> list[dict[str, str | float | int]]:
        return [
            asdict(
                Measure(
                    model,
                    name,
                    sqrt(fmean(value for value, _ in values))
                    if name == "RMSE"
                    else fmean(value for value, _ in values),
                    len(values),
                    sum(count for _, count in values),
                )
            )
            for (model, name), values in self.values.items()
        ]


def fold_audit(fold: Fold) -> dict[str, object]:
    return {
        "train": fold.train,
        "test": fold.test,
        "purged": fold.purged,
        "embargoed": fold.embargo,
        "test_through": fold.test_through,
        "future_training_days": sum(day > fold.test[-1] for day in fold.train),
    }


def top_weights(scores: Vector, top_k: int) -> Vector:
    size = min(top_k, len(scores))
    boundary = np.sort(scores)[-size]
    selected = scores > boundary
    tied = scores == boundary
    return np.asarray(selected + tied * ((size - selected.sum()) / tied.sum()), dtype=np.float64)


def rank_measures(
    metrics: Metrics,
    model: str,
    prediction: Vector,
    absolute: Vector,
    alpha: Vector,
    grade: NDArray[np.int_],
    top_k: int,
) -> None:
    count = len(grade)
    gain = np.array([0, 1, 3, 7, 15])[grade]
    ndcg = ndcg_score([gain], [prediction], k=top_k)
    metrics.add(model, f"NDCG@{top_k}", ndcg, count)
    if np.ptp(prediction) and np.ptp(alpha):
        corr = np.corrcoef(rankdata(prediction), rankdata(alpha))[0, 1]
        metrics.add(model, "Rank IC", corr, count)
    weights = top_weights(prediction, top_k)
    divisor = min(top_k, count)
    metrics.add(model, f"Precision@{top_k}", float(weights @ (grade == 4)) / divisor, count)
    metrics.add(model, "평균 선행수익률", float(weights @ absolute) / divisor, count)
    metrics.add(model, "평균 시장초과수익률", float(weights @ alpha) / divisor, count)


def regression_measures(metrics: Metrics, model: str, prediction: Vector, target: Vector) -> None:
    error = prediction - target
    metrics.add(model, "MAE", float(np.abs(error).mean()), len(error))
    metrics.add(model, "RMSE", float(np.square(error).mean()), len(error))
