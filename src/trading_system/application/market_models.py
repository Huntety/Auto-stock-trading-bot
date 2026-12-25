from collections.abc import Mapping, Sequence
from datetime import date, datetime, time
from math import sqrt
from pathlib import Path
from statistics import pstdev
from typing import Any

import numpy as np
from sklearn.linear_model import LogisticRegression  # type: ignore[import-untyped]

from trading_system.application.model_training import Matrix, Sample, make_matrix, time_split
from trading_system.data.model_store import read_json, write_json
from trading_system.data.repository import ParquetRepository
from trading_system.data.research_inputs import read_bars
from trading_system.data.types import KST, DataError, DataSet
from trading_system.domain.market import DailyBar, Instrument, Market, TradingStatus
from trading_system.domain.models import ModelPolicy
from trading_system.domain.research import Regime

SIGNAL_TIME = time(18)
BENCHMARK_FEATURES = ("return_1d", "return_5d", "return_20d", "volatility_20d")
REGIMES = (Regime.DOWN, Regime.SIDEWAYS, Regime.UP)


def benchmark_bars(data_root: Path, market: Market) -> dict[date, DailyBar]:
    return read_bars(
        ParquetRepository(data_root / "toss"),
        DataSet.BENCHMARK,
        Instrument(market.value, market, market.value, TradingStatus.ACTIVE),
    )


def classify(value: float, threshold: float) -> Regime:
    if value > threshold:
        return Regime.UP
    if value < -threshold:
        return Regime.DOWN
    return Regime.SIDEWAYS


def benchmark_features(
    window: list[DailyBar], cutoff: datetime, *, point_in_time: bool
) -> dict[str, float]:
    if len(window) != 21 or any(
        bar.available_at > cutoff or (point_in_time and bar.collected_at > cutoff) for bar in window
    ):
        return {}
    closes = [float(bar.close) for bar in window]
    daily = [right / left - 1 for left, right in zip(closes[:-1], closes[1:], strict=True)]
    return {
        "return_1d": daily[-1],
        "return_5d": closes[-1] / closes[-6] - 1,
        "return_20d": closes[-1] / closes[0] - 1,
        "volatility_20d": pstdev(daily) * sqrt(252),
    }


def regime_dates(
    bars: Mapping[date, DailyBar], as_of: datetime, *, after: date, signal_time: time
) -> list[date]:
    ordered = [bar for _, bar in sorted(bars.items())]
    return [
        bar.session
        for index, bar in enumerate(ordered[20:], start=20)
        if bar.session > after
        and (cutoff := datetime.combine(bar.session, signal_time, KST)) <= as_of
        and benchmark_features(ordered[index - 20 : index + 1], cutoff, point_in_time=True)
    ]


def rule_regime(
    bars: Mapping[date, DailyBar], policy: ModelPolicy, as_of: datetime
) -> dict[str, Any] | None:
    window = [
        bar
        for day, bar in sorted(bars.items())
        if day <= as_of.astimezone(KST).date() and bar.collected_at <= as_of
    ][-21:]
    values = benchmark_features(window, as_of, point_in_time=False)
    if not values:
        return None
    risk = values["volatility_20d"]
    return {
        "session": window[-1].session,
        "regime": classify(values["return_20d"], policy.regime_threshold),
        "risk": "높음" if risk >= policy.high_volatility else "보통",
        "volatility": risk,
        "return_20d": values["return_20d"],
    }


def regime_samples(
    bars: Mapping[date, DailyBar],
    policy: ModelPolicy,
    start: date,
    end: date,
    as_of: datetime,
    signal_time: time,
) -> list[Sample]:
    ordered = [bar for _, bar in sorted(bars.items())]
    rows = []
    horizon = policy.regime_horizon
    for index in range(20, len(ordered) - 1 - horizon):
        signal = ordered[index].session
        cutoff = datetime.combine(signal, signal_time, KST)
        if not start <= signal <= end or cutoff > as_of:
            continue
        values = benchmark_features(ordered[index - 20 : index + 1], cutoff, point_in_time=True)
        entry, exit_bar = ordered[index + 1], ordered[index + 1 + horizon]
        known = max(entry.collected_at, exit_bar.collected_at)
        if not values or known > as_of:
            continue
        change = float(exit_bar.open / entry.open - 1)
        label = REGIMES.index(classify(change, policy.regime_threshold))
        rows.append(Sample(signal, exit_bar.session, known, values, float(label)))

    return rows


def fit_logistic(
    rows: Sequence[Sample], policy: ModelPolicy, features: Sequence[str]
) -> tuple[Any, Matrix, Matrix]:
    train = make_matrix([row.values for row in rows], features)
    target = np.array([int(row.target) for row in rows])
    if len(np.unique(target)) != len(REGIMES):
        raise DataError("학습 구간에 상승·횡보·하락 라벨이 모두 있어야 합니다.")
    mean = train.mean(axis=0)
    scale = train.std(axis=0)
    scale[scale == 0] = 1
    model = LogisticRegression(alpha=policy.logistic_alpha, random_state=policy.seed, max_iter=1000)
    model.fit((train - mean) / scale, target)
    return model, mean, scale


def train_regime(
    path: Path,
    bars: Mapping[date, DailyBar],
    policy: ModelPolicy,
    start: date,
    end: date,
    as_of: datetime,
    signal_time: time,
) -> dict[str, Any]:
    rows = regime_samples(bars, policy, start, end, as_of, signal_time)
    split = time_split(rows, policy, signal_time, name="시장 국면")
    model, mean, scale = fit_logistic(split.train, policy, BENCHMARK_FEATURES)
    test = make_matrix([row.values for row in split.test], BENCHMARK_FEATURES)
    truth = np.array([int(row.target) for row in split.test])
    probabilities = model.predict_proba((test - mean) / scale)
    majority = int(np.argmax(np.bincount([int(row.target) for row in split.train])))
    write_json(
        path / "regime.json",
        {
            "mean": mean.tolist(),
            "scale": scale.tolist(),
            "coef": model.coef_.tolist(),
            "intercept": model.intercept_.tolist(),
            "classes": model.classes_.tolist(),
        },
    )
    return {
        "regime": {
            "label": "시장 국면 Logistic Regression",
            "features": list(BENCHMARK_FEATURES),
            "horizon": policy.regime_horizon,
            "split": split.metadata(),
            "metrics": {
                "정확도": float(np.mean(np.argmax(probabilities, axis=1) == truth)),
                "다수 클래스 정확도": float(np.mean(truth == majority)),
                "Log loss": float(
                    -np.log(np.clip(probabilities[np.arange(len(truth)), truth], 1e-15, 1)).mean()
                ),
            },
        }
    }


def predict_regime(
    path: Path,
    bars: Mapping[date, DailyBar],
    day: date,
    signal_time: time,
    as_of: datetime,
    policy: ModelPolicy,
) -> dict[str, Any]:
    cutoff = datetime.combine(day, signal_time, KST)
    window = [bar for session, bar in sorted(bars.items()) if session <= day][-21:]
    values = benchmark_features(window, cutoff, point_in_time=True)
    if not window or window[-1].session != day or as_of < cutoff or not values:
        raise DataError("해당 거래일 신호 시각까지 수집된 지수 일봉 21개가 필요합니다.")
    model = read_json(path / "regime.json")
    sample = make_matrix([values], BENCHMARK_FEATURES)[0]
    scaled = (sample - model["mean"]) / model["scale"]
    logits = np.asarray(model["coef"]) @ scaled + model["intercept"]
    weights = np.exp(logits - logits.max())
    probabilities = {
        REGIMES[index].value: float(value)
        for index, value in zip(model["classes"], weights / weights.sum(), strict=True)
    }
    volatility = values["volatility_20d"]
    return {
        "session": day,
        "regime": max(probabilities, key=probabilities.__getitem__),
        "risk": "높음" if volatility >= policy.high_volatility else "보통",
        "volatility": volatility,
        "return_20d": values["return_20d"],
        "probabilities": probabilities,
    }
