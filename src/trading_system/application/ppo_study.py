from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

import numpy as np

from trading_system.application.model_training import StockSample
from trading_system.application.sequence_networks import Adam, Array, softmax
from trading_system.application.validation_metrics import Metrics
from trading_system.domain.backtest import BacktestPolicy
from trading_system.domain.validation import Fold

PPO = "PPO-Clip 정책"
NET_RETURN = "단일 보유 순수익률"
CANDIDATE_LIMIT = 10


@dataclass(frozen=True, slots=True)
class Episode:
    choices: Array
    rewards: Array


def episodes(
    days: Sequence[date],
    cohorts: Mapping[date, list[StockSample]],
    policy: BacktestPolicy,
    top_k: int,
) -> list[Episode]:
    result = []
    prior_exit = date.min
    leverage = min(policy.max_symbol_pct, policy.max_exposure_pct, 100 - policy.cash_reserve_pct)
    # One action selects a stock for precisely one forward label interval, or stays in cash.
    purchase = (1 + policy.slippage_bps / 10_000) * (1 + policy.buy_fee_bps / 10_000)
    proceeds = (1 - policy.slippage_bps / 10_000) * (
        1 - (policy.sell_fee_bps + policy.tax_bps) / 10_000
    )
    for day in days:
        rows = cohorts[day]
        if rows[0].entry_day <= prior_exit:
            continue
        prior_exit = rows[0].exit_day
        candidates = sorted(
            rows,
            key=lambda row: (
                -float(row.values.get("return_5d") or 0),
                row.symbol,
            ),
        )[: min(top_k, CANDIDATE_LIMIT)]
        features = [
            [
                1.0,
                float(row.values.get("return_5d") or 0) * 10,
                float(row.values.get("volatility_20d") or 0) * 10,
            ]
            for row in candidates
        ]
        values = [
            (max(0.0, 1 + row.target) * proceeds / purchase - 1) * leverage / 100
            for row in candidates
        ]
        result.append(
            Episode(np.clip(np.array([*features, [0, 0, 0]]), -5, 5), np.array([*values, 0.0]))
        )
    return result


def fit(steps: Sequence[Episode], seed: int, rounds: int = 24) -> Array:
    random = np.random.default_rng(seed)
    weight = np.zeros(3)
    optimizer = Adam([weight], rate=0.035)
    for _ in range(rounds):
        samples = []
        for item in steps:
            policy = softmax(item.choices @ weight)
            action = int(random.choice(len(policy), p=policy))
            advantage = float(item.rewards[action] - policy @ item.rewards)
            samples.append((item, action, float(policy[action]), advantage))
        dispersion = max(1e-9, float(np.std([advantage for _, _, _, advantage in samples])))
        for _ in range(4):
            gradient = np.zeros_like(weight)
            for item, action, previous_prob, raw_advantage in samples:
                probability = softmax(item.choices @ weight)
                ratio = float(probability[action]) / max(previous_prob, 1e-12)
                advantage = raw_advantage / dispersion
                if (advantage > 0 and ratio > 1.2) or (advantage < 0 and ratio < 0.8):
                    continue
                gradient -= ratio * advantage * (item.choices[action] - probability @ item.choices)
            optimizer.update([gradient / len(samples)])
    return weight


def ppo_for_fold(
    metrics: Metrics,
    fold: Fold,
    cohorts: Mapping[date, list[StockSample]],
    policy: BacktestPolicy,
    top_k: int,
    seed: int,
) -> None:
    train = episodes(fold.train, cohorts, policy, top_k)
    if len(train) < 2:
        return
    weight = fit(train, seed)
    for episode in episodes(fold.test, cohorts, policy, top_k):
        action = int(np.argmax(episode.choices @ weight))
        metrics.add(PPO, NET_RETURN, float(episode.rewards[action]), len(episode.rewards) - 1)
        metrics.add("모멘텀 정책", NET_RETURN, float(episode.rewards[0]), len(episode.rewards) - 1)
        metrics.add(
            "동일 비중 정책",
            NET_RETURN,
            float(episode.rewards[:-1].mean()),
            len(episode.rewards) - 1,
        )
        metrics.add("현금 정책", NET_RETURN, 0.0, len(episode.rewards) - 1)
