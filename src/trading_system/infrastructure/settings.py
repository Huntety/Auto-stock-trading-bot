from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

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
        optional=frozenset({"universe"}),
    )
    raw_mode = config["mode"]
    if not isinstance(raw_mode, str):
        raise ConfigurationError("mode must be BACKTEST or PAPER")
    try:
        mode = RunMode(raw_mode)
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

    return Settings(
        mode=mode,
        data_root=(path.parent / root).resolve(),
        strategy=StrategySettings(horizons, minimum, maximum),
        universe=policy,
    )
