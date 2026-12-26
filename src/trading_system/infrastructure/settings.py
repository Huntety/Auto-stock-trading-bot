from dataclasses import asdict, dataclass
from pathlib import Path
from typing import cast

import yaml

from trading_system.domain.backtest import Allocation, BacktestPolicy
from trading_system.domain.models import ModelPolicy
from trading_system.domain.paper import PaperPolicy
from trading_system.domain.trading import RunMode
from trading_system.domain.universe import UniversePolicy


class ConfigurationError(ValueError):
    """The configuration could not be parsed or validated."""


@dataclass(frozen=True, slots=True)
class StrategySettings:
    horizons: tuple[int, ...]
    min_holding_days: int
    max_holding_days: int


@dataclass(frozen=True, slots=True)
class Settings:
    mode: RunMode
    data_root: Path
    strategy: StrategySettings
    universe: UniversePolicy = UniversePolicy()
    models: ModelPolicy = ModelPolicy()
    backtest: BacktestPolicy = BacktestPolicy()
    paper: PaperPolicy = PaperPolicy()

    @property
    def state_path(self) -> Path:
        return self.data_root / self.mode.value.lower() / "state.sqlite3"


def required_mapping(
    value: object,
    label: str,
    keys: set[str],
    *,
    optional: frozenset[str] = frozenset(),
) -> dict[str, object]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise ConfigurationError(f"{label} must be a mapping with string keys")
    mapping = cast(dict[str, object], value)
    missing = keys - mapping.keys()
    unknown = mapping.keys() - keys - optional
    if missing or unknown:
        raise ConfigurationError(
            f"{label} has invalid keys (missing: {sorted(missing)}, unknown: {sorted(unknown)})"
        )
    return mapping


def positive_integer(value: object, label: str) -> int:
    if type(value) is not int or value <= 0:
        raise ConfigurationError(f"{label} must be a positive integer")
    return value


def load_model_policy(raw: object) -> ModelPolicy:
    defaults = asdict(ModelPolicy())
    supplied = required_mapping(raw, "models", set(), optional=frozenset(defaults))
    for name, value in supplied.items():
        if type(defaults[name]) is int:
            positive_integer(value, f"models.{name}")
        elif type(value) not in (int, float):
            raise ConfigurationError(f"models.{name} must be numeric")
    try:
        return ModelPolicy(**(defaults | supplied))
    except ValueError as error:
        raise ConfigurationError(f"models: {error}") from error


def load_backtest_policy(raw: object) -> BacktestPolicy:
    defaults = asdict(BacktestPolicy())
    supplied = required_mapping(raw, "backtest", set(), optional=frozenset(defaults))
    try:
        for name, value in supplied.items():
            if name == "allocation":
                supplied[name] = Allocation(str(value))
            elif name in {"settlement_days", "holding_days", "max_positions", "emergency_stop"}:
                if type(value) is not type(defaults[name]):
                    raise ValueError(f"{name} has an invalid type")
            elif type(value) not in (int, float):
                raise ValueError(f"{name} must be numeric")
        return BacktestPolicy(**(defaults | supplied))
    except ValueError as error:
        raise ConfigurationError(f"backtest: {error}") from error


def load_paper_policy(raw: object) -> PaperPolicy:
    defaults = asdict(PaperPolicy())
    supplied = required_mapping(raw, "paper", set(), optional=frozenset(defaults))
    for name, value in supplied.items():
        if type(defaults[name]) is int:
            positive_integer(value, f"paper.{name}")
        elif type(value) not in (int, float):
            raise ConfigurationError(f"paper.{name} must be numeric")
    try:
        return PaperPolicy(**(defaults | supplied))
    except ValueError as error:
        raise ConfigurationError(f"paper: {error}") from error


def load_settings(path: Path) -> Settings:
    path = path.resolve()
    try:
        raw: object = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, yaml.YAMLError) as error:
        raise ConfigurationError(f"could not read {path}: {error}") from error

    config = required_mapping(
        raw,
        "config",
        {"mode", "storage", "strategy"},
        optional=frozenset({"universe", "models", "backtest", "paper"}),
    )
    raw_mode = config["mode"]
    if not isinstance(raw_mode, str):
        raise ConfigurationError("mode must be BACKTEST or PAPER")
    try:
        mode = RunMode(raw_mode)
        if mode is RunMode.LIVE:
            raise ValueError("live is a separate desktop workflow")
    except ValueError as error:
        raise ConfigurationError("mode must be BACKTEST or PAPER") from error

    storage = required_mapping(config["storage"], "storage", {"root"})
    root = storage["root"]
    if not isinstance(root, str) or not root.strip():
        raise ConfigurationError("storage.root must be a nonempty path")

    strategy = required_mapping(
        config["strategy"], "strategy", {"horizons", "min_holding_days", "max_holding_days"}
    )
    raw_horizons = strategy["horizons"]
    if not isinstance(raw_horizons, list) or not raw_horizons:
        raise ConfigurationError("strategy.horizons must be a nonempty list")
    horizons = tuple(positive_integer(value, "strategy.horizons[]") for value in raw_horizons)
    if len(horizons) != len(set(horizons)):
        raise ConfigurationError("strategy.horizons must not contain duplicates")

    minimum = positive_integer(strategy["min_holding_days"], "strategy.min_holding_days")
    maximum = positive_integer(strategy["max_holding_days"], "strategy.max_holding_days")
    if minimum > maximum:
        raise ConfigurationError("minimum holding days cannot exceed maximum holding days")

    policy = UniversePolicy()
    if "universe" in config:
        keys = {"kospi_limit", "kosdaq_limit", "window", "minimum_listing_sessions"}
        universe = required_mapping(config["universe"], "universe", keys)
        policy = UniversePolicy(
            **{field: positive_integer(universe[field], f"universe.{field}") for field in keys}
        )

    models = load_model_policy(config.get("models", {}))
    backtest = load_backtest_policy(config.get("backtest", {}))
    return Settings(
        mode=mode,
        data_root=(path.parent / root).resolve(),
        strategy=StrategySettings(horizons, minimum, maximum),
        universe=policy,
        models=models,
        backtest=backtest,
        paper=load_paper_policy(config.get("paper", {})),
    )
