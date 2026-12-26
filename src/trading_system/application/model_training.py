from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from math import ceil, isfinite
from pathlib import Path
from typing import Any

import lightgbm as lgb
import numpy as np
from numpy.typing import NDArray
from sklearn.metrics import ndcg_score  # type: ignore[import-untyped]

from trading_system.data.model_store import ResearchBundle
from trading_system.data.types import KST, DataError
from trading_system.domain.market import Market
from trading_system.domain.models import ModelPolicy

type Matrix = NDArray[np.float64]
type FeatureValues = Mapping[str, float | None]


@dataclass(frozen=True, slots=True)
class Sample:
    day: date
    exit_day: date
    known_at: datetime
    values: FeatureValues
    target: float


@dataclass(frozen=True, slots=True)
class StockSample(Sample):
    symbol: str
    market: Market
    grade: int | None
    entry_day: date
    benchmark_return: float | None


@dataclass(slots=True)
class Split[S: Sample]:
    train: list[S]
    test: list[S]
    first_test: date
    purged: int

    def metadata(self) -> dict[str, object]:
        return {
            "train_start": self.train[0].day,
            "train_end": self.train[-1].day,
            "train_rows": len(self.train),
            "train_days": len({row.day for row in self.train}),
            "test_start": self.first_test,
            "test_end": self.test[-1].day,
            "test_rows": len(self.test),
            "test_days": len({row.day for row in self.test}),
            "purged_rows": self.purged,
            "evaluated_through": max(
                max(row.exit_day, row.known_at.astimezone(KST).date()) for row in self.test
            ),
        }


def time_split[S: Sample](
    rows: Sequence[S], policy: ModelPolicy, signal_time: time, *, name: str
) -> Split[S]:
    days = sorted({row.day for row in rows})
    holdout_days = max(policy.min_test_days, ceil(len(days) * policy.holdout_fraction))
    if len(days) < policy.min_train_days + holdout_days:
        raise DataError(f"{name}의 학습·검증 거래일이 부족합니다. 사용 가능 {len(days)}일")
    first_test = days[-holdout_days]
    cutoff = datetime.combine(first_test, signal_time, KST)
    ordered = sorted(rows, key=lambda row: row.day)
    test = [row for row in ordered if row.day >= first_test]
    train = [
        row
        for row in ordered
        if row.day < first_test and row.exit_day < first_test and row.known_at < cutoff
    ]
    available = len({row.day for row in train})
    if available < policy.min_train_days:
        raise DataError(f"{name}의 라벨 공개시점 검증 후 학습 거래일이 부족합니다. {available}일")
    return Split(train, test, first_test, len(ordered) - len(train) - len(test))


def is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def features_of(row: dict[str, Any], *, keys: frozenset[str]) -> FeatureValues:
    return {
        name: float(value) for name, value in row.items() if name not in keys and is_number(value)
    }


def make_matrix(rows: Sequence[FeatureValues], names: Sequence[str]) -> Matrix:
    return np.array(
        [
            [value if (value := row.get(name)) is not None else np.nan for name in names]
            for row in rows
        ],
        dtype=np.float64,
    )


def fit_matrix[S: Sample](split: Split[S]) -> tuple[list[str], Matrix, Matrix]:
    names = sorted({name for row in split.train for name in row.values})
    if not names:
        raise DataError("학습 구간에 관측된 특징이 없습니다.")
    train = make_matrix([row.values for row in split.train], names)
    test = make_matrix([row.values for row in split.test], names)
    if np.isnan(test).all(axis=1).any():
        raise DataError("검증 구간에 학습 특징이 하나도 없는 행이 있습니다.")
    return names, train, test


def stock_feature_rows(bundle: ResearchBundle) -> dict[tuple[str, date], FeatureValues]:
    bundle.require_training()
    feature_rows = bundle.rows("features")
    features = {
        (row["symbol"], row["session"]): features_of(row, keys=frozenset({"symbol", "session"}))
        for row in feature_rows
    }
    if len(features) != len(feature_rows):
        raise DataError("특징 자료에 종목·거래일 중복이 있습니다.")
    return features


def load_stock_samples(
    bundle: ResearchBundle,
    horizons: set[int],
    *,
    features: Mapping[tuple[str, date], FeatureValues] | None = None,
) -> dict[int, list[StockSample]]:
    bundle.require_training()
    if features is None:
        features = stock_feature_rows(bundle)
    output: dict[int, list[StockSample]] = defaultdict(list)
    seen = set()
    for row in bundle.rows("labels", filters=[("horizon", "in", sorted(horizons))]):
        day = row["signal_session"]
        key = (row["symbol"], day)
        identity = (*key, row["horizon"])
        if identity in seen:
            raise DataError("라벨 자료에 종목·거래일·예측 기간 중복이 있습니다.")
        seen.add(identity)
        known = row["available_at"]
        if (
            not isinstance(day, date)
            or not bundle.start <= day <= bundle.end
            or not isinstance(known, datetime)
            or known.utcoffset() is None
            or not isinstance(row["entry_session"], date)
            or not isinstance(row["exit_session"], date)
            or not day < row["entry_session"] < row["exit_session"]
            or not datetime.combine(row["exit_session"], time.min, KST) <= known <= bundle.as_of
            or not is_number(row["absolute_return"])
        ):
            continue
        output[row["horizon"]].append(
            StockSample(
                day,
                row["exit_session"],
                known,
                features.get(key, {}),
                row["absolute_return"],
                row["symbol"],
                Market(row["market"]),
                row["rank_grade"],
                row["entry_session"],
                float(row["benchmark_return"]) if is_number(row["benchmark_return"]) else None,
            )
        )
    return output


def ranking_groups(rows: Sequence[StockSample]) -> list[list[StockSample]]:
    grouped: dict[date, list[StockSample]] = defaultdict(list)
    for row in rows:
        grouped[row.day].append(row)
    return [
        sorted(group, key=lambda row: row.symbol)
        for _, group in sorted(grouped.items())
        if all(row.values and row.grade is not None and 0 <= row.grade <= 4 for row in group)
        and len({row.grade for row in group}) > 1
    ]


def lightgbm_settings(policy: ModelPolicy) -> dict[str, Any]:
    return {
        "n_estimators": policy.rounds,
        "learning_rate": policy.learning_rate,
        "num_leaves": policy.num_leaves,
        "min_child_samples": policy.min_leaf,
        "random_state": policy.seed,
        "n_jobs": 1,
        "verbosity": -1,
        "deterministic": True,
        "force_col_wise": True,
    }


def stock_models(
    path: Path, bundle: ResearchBundle, policy: ModelPolicy, horizons: tuple[int, ...]
) -> dict[str, Any]:
    if not horizons or any(horizon <= 0 for horizon in horizons):
        raise DataError("양수인 예측 기간을 선택하세요.")
    samples = load_stock_samples(bundle, set(horizons) | {policy.rank_horizon})
    family = f"LambdaRank {policy.rank_horizon}일"
    groups = ranking_groups(samples.get(policy.rank_horizon, []))
    rank_split = time_split(
        [row for group in groups for row in group], policy, bundle.signal_time, name=family
    )
    # Phase 4 grades share the cohort's last label availability. Reapply grouping to enforce
    # complete, comparable dates if a source row is incomplete or cannot cross the cutoff.
    group_sizes = {group[0].day: len(group) for group in groups}
    train_groups = [
        group
        for group in ranking_groups(rank_split.train)
        if len(group) == group_sizes[group[0].day]
    ]
    if len(train_groups) < policy.min_train_days:
        raise DataError("검증 경계를 통과한 완전한 LambdaRank 거래일 그룹이 부족합니다.")
    rank_split.purged += len(rank_split.train) - sum(map(len, train_groups))
    rank_split.train = [row for group in train_groups for row in group]
    test_groups = ranking_groups(rank_split.test)
    splits = {
        horizon: time_split(
            [row for row in samples.get(horizon, []) if row.values],
            policy,
            bundle.signal_time,
            name=f"수익률 {horizon}일",
        )
        for horizon in sorted(set(horizons))
    }
    common = lightgbm_settings(policy)
    names, train, test = fit_matrix(rank_split)
    ranker = lgb.LGBMRanker(objective="lambdarank", label_gain=[0, 1, 3, 7, 15], **common)
    ranker.fit(train, [row.grade for row in rank_split.train], group=list(map(len, train_groups)))
    ranker.booster_.save_model(str(path / "rank.txt"))
    scores = np.asarray(ranker.booster_.predict(test, num_threads=1), dtype=np.float64)
    gains = np.array([0, 1, 3, 7, 15])
    evaluations = []
    momentum = []
    offset = 0
    for group in test_groups:
        end = offset + len(group)
        truth = gains[[row.grade for row in group if row.grade is not None]]
        evaluations.append(ndcg_score([truth], [scores[offset:end]], k=5))
        baseline = [row.values.get("return_5d") for row in group]
        if all(value is not None for value in baseline):
            momentum.append(ndcg_score([truth], [baseline], k=5))
        offset = end
    parts: dict[str, Any] = {
        "rank": {
            "label": family,
            "features": names,
            "horizon": policy.rank_horizon,
            "split": rank_split.metadata(),
            "metrics": {"NDCG@5": float(np.mean(evaluations))},
        }
    }
    # Compare on identical dates whenever the momentum baseline has full coverage.
    if len(momentum) == len(evaluations):
        parts["rank"]["metrics"]["모멘텀 NDCG@5"] = float(np.mean(momentum))

    for horizon, split in splits.items():
        names, train, test = fit_matrix(split)
        regressor = lgb.LGBMRegressor(objective="regression", **common)
        regressor.fit(train, [row.target for row in split.train])
        name = f"return_{horizon}"
        regressor.booster_.save_model(str(path / f"{name}.txt"))
        truth = np.array([row.target for row in split.test], dtype=np.float64)
        difference = (
            np.asarray(regressor.booster_.predict(test, num_threads=1), dtype=np.float64) - truth
        )
        baseline_return = float(np.median([row.target for row in split.train]))
        parts[name] = {
            "label": f"절대수익률 {horizon}일",
            "features": names,
            "horizon": horizon,
            "split": split.metadata(),
            "metrics": {
                "MAE": float(np.mean(np.abs(difference))),
                "RMSE": float(np.sqrt(np.mean(difference**2))),
                "중앙값 MAE": float(np.mean(np.abs(baseline_return - truth))),
            },
        }
    return parts
