from collections.abc import Mapping, Sequence
from datetime import date

import numpy as np

from trading_system.application.model_training import FeatureValues, StockSample
from trading_system.application.sequence_networks import LSTM, TRANSFORMER, Array, SequenceRegressor
from trading_system.data.types import DataError
from trading_system.domain.validation import AdvancedPolicy

MAX_FIT_ROWS = 12_000


class CausalWindows:
    def __init__(
        self,
        calendar: Sequence[date],
        values: Mapping[tuple[str, date], FeatureValues],
        policy: AdvancedPolicy,
    ) -> None:
        self.calendar = calendar
        self.index = {day: index for index, day in enumerate(calendar)}
        self.values = values
        self.policy = policy

    def raw(self, rows: Sequence[StockSample], features: Sequence[str]) -> Array:
        windows = np.full((len(rows), self.policy.window, len(features)), np.nan)
        for row_index, row in enumerate(rows):
            stop = self.index[row.day] + 1
            sessions = self.calendar[max(0, stop - self.policy.window) : stop]
            offset = self.policy.window - len(sessions)
            for index, day in enumerate(sessions, start=offset):
                value = self.values.get((row.symbol, day), {})
                windows[row_index, index] = [
                    amount if (amount := value.get(name)) is not None else np.nan
                    for name in features
                ]
        return windows

    def predict(
        self,
        train: list[StockSample],
        test: list[StockSample],
        features: list[str],
        seed: int,
    ) -> dict[str, Array]:
        start = max(0, len(train) - MAX_FIT_ROWS)
        while start > 0 and start < len(train) - 1 and train[start].day == train[start - 1].day:
            start += 1
        active = train[start:]
        raw = self.raw(active, features)
        count = np.isfinite(raw).sum(axis=(0, 1))
        mean = np.nansum(raw, axis=(0, 1)) / np.maximum(count, 1)
        scale = np.sqrt(np.nansum((raw - mean) ** 2, axis=(0, 1)) / np.maximum(count, 1))
        scale[scale < 1e-9] = 1.0

        def transform(values: Array) -> Array:
            present = np.isfinite(values)
            normalized = np.clip((values - mean) / scale, -12, 12)
            return np.concatenate((np.where(present, normalized, 0), present.astype(float)), axis=2)

        fit = transform(raw)
        del raw
        truth = np.array([row.target for row in active])
        result = {}
        for name in (LSTM, TRANSFORMER):
            net = SequenceRegressor(name, fit.shape[2], self.policy.width, seed)
            net.fit(fit, truth, self.policy.epochs)
            prediction = np.concatenate(
                [
                    net.predict(transform(self.raw(test[begin : begin + 256], features)))
                    for begin in range(0, len(test), 256)
                ]
            )
            if not np.isfinite(prediction).all():
                raise DataError(f"{name} 학습에서 유한한 예측값을 만들지 못했습니다.")
            result[name] = prediction
        return result
