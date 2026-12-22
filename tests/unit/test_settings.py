from pathlib import Path

import pytest

from trading_system.domain.trading import RunMode
from trading_system.infrastructure.settings import ConfigurationError, load_settings


def test_default_config_resolves_relative_to_yaml(monkeypatch: pytest.MonkeyPatch) -> None:
    project = Path(__file__).resolve().parents[2]
    monkeypatch.chdir(project / "tests")
    settings = load_settings(Path("../configs/config.yaml"))

    assert settings.mode is RunMode.BACKTEST
    assert settings.state_path == project / "data" / "backtest" / "state.sqlite3"
    assert settings.strategy.horizons == (3, 5, 10)
    assert (settings.strategy.min_holding_days, settings.strategy.max_holding_days) == (3, 10)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("BACKTEST", "LIVE", "mode must be BACKTEST or PAPER"),
        ("[3, 5, 10]", "[3, 3]", "duplicates"),
        ("[3, 5, 10]", "[true, 5]", "positive integer"),
        ("min_holding_days: 3", "min_holding_days: 11", "cannot exceed"),
        ("  root:", "  typo:", "invalid keys"),
        ("[3, 5, 10]", "[3,", "could not read"),
    ],
)
def test_invalid_config_is_rejected(tmp_path: Path, old: str, new: str, message: str) -> None:
    project = Path(__file__).resolve().parents[2]
    sample = (project / "configs/config.yaml").read_text(encoding="utf-8")
    config = tmp_path / "settings.yaml"
    config.write_text(sample.replace(old, new), encoding="utf-8")
    with pytest.raises(ConfigurationError, match=message):
        load_settings(config)
