import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from trading_system.domain.trading import RunMode
from trading_system.infrastructure.settings import Settings, StrategySettings
from trading_system.infrastructure.state import StateError, initialize_state


def test_state_can_reopen_and_separates_modes(tmp_path: Path) -> None:
    backtest = Settings(RunMode.BACKTEST, tmp_path, StrategySettings((3, 5, 10), 3, 10))
    paper = replace(backtest, mode=RunMode.PAPER)

    initialize_state(backtest)
    initialize_state(backtest)
    initialize_state(paper)

    assert backtest.state_path != paper.state_path
    for settings in (backtest, paper):
        with closing(sqlite3.connect(settings.state_path)) as connection:
            assert connection.execute("SELECT mode FROM run_metadata").fetchall() == [
                (settings.mode.value,)
            ]


def test_state_rejects_database_copied_from_other_mode(tmp_path: Path) -> None:
    paper = Settings(RunMode.PAPER, tmp_path, StrategySettings((3, 5, 10), 3, 10))
    backtest = replace(paper, mode=RunMode.BACKTEST)
    initialize_state(paper)
    backtest.state_path.parent.mkdir()
    backtest.state_path.write_bytes(paper.state_path.read_bytes())

    with pytest.raises(StateError, match="does not belong"):
        initialize_state(backtest)
