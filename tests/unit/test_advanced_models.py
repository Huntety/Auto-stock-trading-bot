import numpy as np
import pytest

from trading_system.application.advanced_regimes import GaussianRegime
from trading_system.application.sequence_networks import LSTM, TRANSFORMER, SequenceRegressor


@pytest.mark.parametrize("family", [LSTM, TRANSFORMER])
def test_sequence_derivatives_match_finite_differences(family: str) -> None:
    generator = np.random.default_rng(3)
    inputs = generator.normal(size=(4, 3, 2))
    target = generator.normal(size=4)
    model = SequenceRegressor(family, 2, 4, seed=7)
    _, gradients = model.forward(inputs, model.parameters, target)
    for weight, gradient in zip(model.parameters, gradients, strict=True):
        for index in list(np.ndindex(weight.shape))[:3]:
            center = weight[index]
            weight[index] = center + 1e-5
            high, _ = model.forward(inputs, model.parameters, None)
            weight[index] = center - 1e-5
            low, _ = model.forward(inputs, model.parameters, None)
            weight[index] = center
            loss_change = np.square(high - target).mean() - np.square(low - target).mean()
            numerical = loss_change / (4e-5)
            assert gradient[index] == pytest.approx(float(numerical), abs=1e-6)


@pytest.mark.parametrize("family", [LSTM, TRANSFORMER])
def test_sequence_training_uses_history(family: str) -> None:
    inputs = np.random.default_rng(2).normal(size=(192, 4, 2))
    target = 0.07 * inputs[:, -1, 0] + 0.02 * inputs[:, -2, 1]
    model = SequenceRegressor(family, 2, 8, seed=42)
    model.fit(inputs[:160], target[:160], epochs=24)
    forecast = model.predict(inputs[160:])
    assert np.isfinite(forecast).all()
    assert np.abs(forecast - target[160:]).mean() < np.abs(target[160:]).mean()


def test_hmm_filter_is_normalized_and_does_not_see_future() -> None:
    generator = np.random.default_rng(4)
    data = generator.normal(size=(60, 2)) + np.repeat([-2, 0, 2], 20)[:, None]
    label = np.repeat([0, 1, 2], 20).astype(float)
    model = GaussianRegime()
    model.fit(data, label, [True] + [False] * 59)
    initial = model.predict(data[:3], [True, False, False])
    extended = model.predict(data, [True] + [False] * 59)
    assert np.allclose(initial, extended[:3])
    assert np.allclose(extended.sum(axis=1), 1)
    assert np.mean(extended.argmax(axis=1) == label) > 0.7
