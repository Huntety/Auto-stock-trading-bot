from collections.abc import Mapping, Sequence
from datetime import date

import numpy as np

from trading_system.application.market_models import BENCHMARK_FEATURES, REGIMES
from trading_system.application.model_training import Sample, make_matrix
from trading_system.application.sequence_networks import Array


def starts(rows: Sequence[Sample], calendar: Mapping[date, int]) -> list[bool]:
    return [
        i == 0 or calendar[row.day] != calendar[rows[i - 1].day] + 1 for i, row in enumerate(rows)
    ]


class GaussianRegime:
    def __init__(self, states: int = 3) -> None:
        self.states = states
        self.prior = np.full(states, 1 / states)
        self.transition = np.ones((states, states)) * (0.15 / (states - 1))
        np.fill_diagonal(self.transition, 0.85)
        self.mapping = np.full((states, len(REGIMES)), 1 / len(REGIMES))
        self.centers: Array = np.empty((0, 0))
        self.variance: Array = np.empty((0, 0))

    def _emissions(self, rows: Array) -> Array:
        log = -0.5 * (np.log(self.variance) + (rows[:, None] - self.centers) ** 2 / self.variance)
        log = log.sum(axis=2)
        return np.exp(np.maximum(log - log.max(axis=1, keepdims=True), -300))

    def _forward(self, likelihood: Array, reset: Sequence[bool]) -> tuple[Array, Array]:
        values = np.empty_like(likelihood)
        scales = np.empty(len(likelihood))
        for index, emit in enumerate(likelihood):
            weight = self.prior if reset[index] else values[index - 1] @ self.transition
            result = weight * emit
            scales[index] = max(float(result.sum()), 1e-250)
            values[index] = result / scales[index]
        return values, scales

    def fit(self, rows: Array, target: Array, reset: list[bool], iterations: int = 12) -> None:
        order = np.argsort(rows[:, 0], kind="stable")
        self.centers = np.stack(
            [rows[group].mean(axis=0) for group in np.array_split(order, self.states)]
        )
        self.variance = np.broadcast_to(
            np.maximum(rows.var(axis=0), 0.05), self.centers.shape
        ).copy()
        for _ in range(iterations):
            emit = self._emissions(rows)
            forward, scale = self._forward(emit, reset)
            backward = np.ones_like(forward)
            counts = np.full_like(self.transition, 0.01)
            for index in range(len(rows) - 2, -1, -1):
                if not reset[index + 1]:
                    tail = emit[index + 1] * backward[index + 1]
                    backward[index] = (self.transition @ tail) / scale[index + 1]
                    counts += forward[index, :, None] * self.transition * tail / scale[index + 1]
            posterior = forward * backward
            posterior /= np.maximum(posterior.sum(axis=1, keepdims=True), 1e-250)
            mass = posterior.sum(axis=0)
            means = (posterior.T @ rows + self.centers * 0.001) / (mass[:, None] + 0.001)
            variance = (posterior.T @ rows**2) / np.maximum(mass[:, None], 1e-10) - means**2
            self.variance = np.maximum(variance, 0.05)
            self.centers = means
            self.transition = counts / counts.sum(axis=1, keepdims=True)
            prior = posterior[reset].sum(axis=0) + 0.01
            self.prior = prior / prior.sum()
        filtered, _ = self._forward(self._emissions(rows), reset)
        labels = np.eye(len(REGIMES))[target.astype(int)]
        mapping = filtered.T @ labels + 0.01
        self.mapping = mapping / mapping.sum(axis=1, keepdims=True)

    def predict(self, rows: Array, reset: list[bool]) -> Array:
        filtered, _ = self._forward(self._emissions(rows), reset)
        return np.asarray(filtered @ self.mapping, dtype=np.float64)


def hmm_probabilities(
    train: list[Sample], test: list[Sample], calendar: Mapping[date, int]
) -> Array:
    fit = make_matrix([row.values for row in train], BENCHMARK_FEATURES)
    evaluate = make_matrix([row.values for row in test], BENCHMARK_FEATURES)
    mean = fit.mean(axis=0)
    scale = np.maximum(fit.std(axis=0), 1e-8)
    model = GaussianRegime()
    model.fit(
        (fit - mean) / scale, np.array([row.target for row in train]), starts(train, calendar)
    )
    return model.predict((evaluate - mean) / scale, starts(test, calendar))
