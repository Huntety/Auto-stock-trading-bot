import argparse
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path

from trading_system.infrastructure.settings import ConfigurationError, load_settings
from trading_system.infrastructure.state import StateError, initialize_state


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stock trading system, Phase 0")
    parser.add_argument("--config", type=Path, default=Path("configs/config.yaml"))
    parser.add_argument("command", choices=("check", "init-state"), nargs="?", default="check")
    args = parser.parse_args(argv)

    try:
        settings = load_settings(args.config)
        if args.command == "init-state":
            initialize_state(settings)
    except (ConfigurationError, StateError, OSError, sqlite3.Error) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    strategy = settings.strategy
    print(f"Mode: {settings.mode.value}")
    print(f"Prediction horizons: {', '.join(map(str, strategy.horizons))} sessions")
    print(f"Holding period: {strategy.min_holding_days}-{strategy.max_holding_days} sessions")
    if args.command == "init-state":
        print(f"State ready: {settings.state_path}")
    else:
        print(f"State path: {settings.state_path}")
    return 0
