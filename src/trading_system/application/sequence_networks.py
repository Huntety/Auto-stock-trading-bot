from collections.abc import Callable
from math import sqrt

import numpy as np
from numpy.typing import NDArray

type Array = NDArray[np.float64]
type Forward = Callable[[Array, list[Array], Array | None], tuple[Array, list[Array]]]

LSTM = "LSTM"
TRANSFORMER = "Transformer"


def softmax(logits: Array) -> Array:
    weights = np.exp(logits - logits.max(axis=-1, keepdims=True))
    return weights / weights.sum(axis=-1, keepdims=True)


def sigmoid(values: Array) -> Array:
    return 1.0 / (1.0 + np.exp(-np.clip(values, -40.0, 40.0)))


class Adam:
    def __init__(self, values: list[Array], rate: float = 0.008) -> None:
        self.values = values
        self.mean = [np.zeros_like(item) for item in values]
        self.square = [np.zeros_like(item) for item in values]
        self.step = 0
        self.rate = rate

    def update(self, gradients: list[Array]) -> None:
        self.step += 1
        for i, (parameter, gradient) in enumerate(zip(self.values, gradients, strict=True)):
            bounded = np.clip(gradient, -2, 2)
            self.mean[i] = 0.9 * self.mean[i] + 0.1 * bounded
            self.square[i] = 0.999 * self.square[i] + 0.001 * bounded**2
            mean = self.mean[i] / (1 - 0.9**self.step)
            square = self.square[i] / (1 - 0.999**self.step)
            parameter -= self.rate * mean / (np.sqrt(square) + 1e-8)


def lstm(x: Array, parameters: list[Array], target: Array | None) -> tuple[Array, list[Array]]:
    kernel, bias, head, intercept = parameters
    hidden = np.zeros((len(x), len(head)))
    cell = np.zeros_like(hidden)
    cache = []
    for step in range(x.shape[1]):
        joined = np.concatenate((x[:, step], hidden), axis=1)
        gates = np.split(joined @ kernel + bias, 4, axis=1)
        i, f, o = [sigmoid(value) for value in gates[:3]]
        g = np.tanh(gates[3])
        previous = cell
        cell = f * cell + i * g
        opened = np.tanh(cell)
        hidden = o * opened
        cache.append((joined, previous, i, f, o, g, opened))

    prediction = hidden @ head + intercept[0]
    if target is None:
        return prediction, []
    error = (prediction - target) / len(x)
    d_head = hidden.T @ error
    d_hidden = error[:, None] * head
    d_cell = np.zeros_like(cell)
    d_kernel = np.zeros_like(kernel)
    d_bias = np.zeros_like(bias)
    for joined, previous, i, f, o, g, opened in reversed(cache):
        d_cell += d_hidden * o * (1 - opened**2)
        d_gate = np.concatenate(
            (
                d_cell * g * i * (1 - i),
                d_cell * previous * f * (1 - f),
                d_hidden * opened * o * (1 - o),
                d_cell * i * (1 - g**2),
            ),
            axis=1,
        )
        d_kernel += joined.T @ d_gate
        d_bias += d_gate.sum(axis=0)
        d_hidden = d_gate @ kernel[-len(head) :].T
        d_cell *= f
    return prediction, [d_kernel, d_bias, d_head, np.array([error.sum()])]


def transformer(
    x: Array,
    parameters: list[Array],
    target: Array | None,
) -> tuple[Array, list[Array]]:
    embed, q, k, v, project, expand, contract, head, intercept = parameters
    width = len(head)
    position = np.arange(x.shape[1])[:, None] / 10.0 ** (np.arange(width) / width)
    position[:, ::2] = np.sin(position[:, ::2])
    position[:, 1::2] = np.cos(position[:, 1::2])
    tokens = x @ embed + position
    queries = tokens[:, -1] @ q
    keys = tokens @ k
    values = tokens @ v
    scale = sqrt(width)
    attention = softmax(np.einsum("bd,btd->bt", queries, keys) / scale)
    context = np.einsum("bt,btd->bd", attention, values)
    mixed = tokens[:, -1] + context @ project
    hidden = np.tanh(mixed @ expand)
    output = mixed + hidden @ contract
    prediction = output @ head + intercept[0]
    if target is None:
        return prediction, []

    error = (prediction - target) / len(x)
    d_head = output.T @ error
    d_output = error[:, None] * head
    d_contract = hidden.T @ d_output
    d_hidden = (d_output @ contract.T) * (1 - hidden**2)
    d_expand = mixed.T @ d_hidden
    d_mixed = d_output + d_hidden @ expand.T
    d_project = context.T @ d_mixed
    d_context = d_mixed @ project.T
    d_attention = np.einsum("bd,btd->bt", d_context, values)
    d_logit = attention * (d_attention - (d_attention * attention).sum(axis=1, keepdims=True))
    d_query = np.einsum("bt,btd->bd", d_logit, keys) / scale
    d_key = d_logit[:, :, None] * queries[:, None, :] / scale
    d_value = attention[:, :, None] * d_context[:, None, :]
    flattened = tokens.reshape(-1, width)
    d_q = tokens[:, -1].T @ d_query
    d_k = flattened.T @ d_key.reshape(-1, width)
    d_v = flattened.T @ d_value.reshape(-1, width)
    d_tokens = d_key @ k.T + d_value @ v.T
    d_tokens[:, -1] += d_mixed + d_query @ q.T
    d_embed = x.reshape(-1, x.shape[2]).T @ d_tokens.reshape(-1, width)
    return prediction, [
        d_embed,
        d_q,
        d_k,
        d_v,
        d_project,
        d_expand,
        d_contract,
        d_head,
        np.array([error.sum()]),
    ]


class SequenceRegressor:
    def __init__(self, family: str, features: int, width: int, seed: int) -> None:
        rng = np.random.default_rng(seed)

        def weight(inputs: int, outputs: int) -> Array:
            return rng.normal(0, 1 / sqrt(inputs), size=(inputs, outputs))

        self.random = rng
        if family == LSTM:
            bias = np.zeros(4 * width)
            bias[width : 2 * width] = 1
            self.forward: Forward = lstm
            self.parameters = [weight(features + width, 4 * width), bias]
        elif family == TRANSFORMER:
            self.forward = transformer
            self.parameters = [
                weight(features, width),
                *[weight(width, width) for _ in range(4)],
                weight(width, 2 * width),
                weight(2 * width, width),
            ]
        else:
            raise ValueError(f"unknown sequence model {family}")
        self.parameters += [weight(width, 1)[:, 0], np.zeros(1)]
        self.mean = 0.0
        self.scale = 1.0

    def fit(self, x: Array, target: Array, epochs: int) -> None:
        self.mean = float(target.mean())
        self.scale = max(float(target.std()), 1e-6)
        normalized = (target - self.mean) / self.scale
        optimizer = Adam(self.parameters)
        for _ in range(epochs):
            order = self.random.permutation(len(x))
            for start in range(0, len(order), 128):
                batch = order[start : start + 128]
                _, gradients = self.forward(x[batch], self.parameters, normalized[batch])
                optimizer.update(gradients)

    def predict(self, x: Array) -> Array:
        prediction, _ = self.forward(x, self.parameters, None)
        return prediction * self.scale + self.mean
