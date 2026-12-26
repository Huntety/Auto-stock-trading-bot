import argparse
import json
import sqlite3
import sys
from collections.abc import Sequence
from contextlib import suppress
from datetime import date, time
from pathlib import Path
from threading import Event
from uuid import UUID

from trading_system.application.close_capture import (
    now_kst,
    prepare_captured_training,
    refresh_close_universe,
    scheduled_capture,
)
from trading_system.application.paper_automation import run_paper_automation
from trading_system.application.paper_checks import (
    check_paper_quote,
    restore_paper_check,
    run_live_paper_test,
)
from trading_system.application.prepare_data import prepare_data
from trading_system.data.public_data_http import load_public_data_key
from trading_system.data.toss_http import TossClient, TossCredentials
from trading_system.data.toss_paper import TossPaperFeed
from trading_system.data.types import DataError, DateSpan
from trading_system.data.universe_files import atomic_json
from trading_system.domain.paper import PaperError
from trading_system.infrastructure.settings import ConfigurationError, load_settings
from trading_system.infrastructure.state import StateError, initialize_state


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stock trading system")
    parser.add_argument("--config", type=Path, default=Path("configs/config.yaml"))
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("check")
    commands.add_parser("init-state")
    for operation in ("capture-close", "prepare-close-training", "refresh-close-universe"):
        commands.add_parser(operation).add_argument("--report", type=Path)

    preparation = commands.add_parser("prepare-data")
    preparation.add_argument("--start", required=True, type=date.fromisoformat)
    preparation.add_argument("--end", required=True, type=date.fromisoformat)
    preparation.add_argument("--signal-time", type=time.fromisoformat, default=time(21))
    source = preparation.add_mutually_exclusive_group()
    source.add_argument("--universe-zip", type=Path)
    source.add_argument("--public-data", action="store_true")
    preparation.add_argument("--status-csv", type=Path)
    preparation.add_argument("--preview-symbol")
    preparation.add_argument("--report", type=Path)

    paper = commands.add_parser("paper-check")
    paper.add_argument("symbol")
    paper.add_argument("--replay", action="store_true")
    paper.add_argument("--report", type=Path)

    commands.add_parser("paper-auto").add_argument("--report", type=Path)
    live_paper_test = commands.add_parser("paper-live-test")
    live_paper_test.add_argument("symbol")
    live_paper_test.add_argument("--session", type=date.fromisoformat, required=True)
    live_paper_test.add_argument("--report", type=Path)

    recovery = commands.add_parser("paper-restore")
    recovery.add_argument("run_id", type=UUID)
    recovery.add_argument("--replay", action="store_true")
    recovery.add_argument("--report", type=Path)
    args = parser.parse_args(argv)

    try:
        settings = load_settings(args.config)
        outcome: dict[str, object]
        if args.command == "prepare-close-training":
            print_report(prepare_captured_training(settings, now_kst()), args.report)
            return 0
        if args.command in ("capture-close", "refresh-close-universe"):
            home = args.config.resolve().parent.parent
            credentials = TossCredentials.load(home)
            if credentials is None:
                raise DataError("프로젝트 .env의 토스증권 Open API 키를 확인하세요.")
            if args.command == "capture-close":
                outcome = scheduled_capture(settings, credentials)
            else:
                outcome = refresh_close_universe(settings, load_public_data_key(home), credentials)
            print_report(outcome, args.report)
            return 0
        if args.command == "prepare-data":
            if args.status_csv is not None and not args.public_data:
                raise DataError("--status-csv는 --public-data와 함께 사용하세요.")
            outcome = prepare_data(
                settings,
                DateSpan(args.start, args.end),
                args.signal_time,
                preview_symbol=args.preview_symbol,
                universe_zip=args.universe_zip,
                public_data_key=(
                    load_public_data_key(args.config.resolve().parent.parent)
                    if args.public_data
                    else None
                ),
                status_csv=args.status_csv,
            )
            print_report(outcome, args.report)
            return 0 if outcome["outcome"] in ("training", "preview") else 2
        if args.command == "paper-check":
            credentials = TossCredentials.load(args.config.resolve().parent.parent)
            if credentials is None:
                raise DataError("프로젝트 .env의 토스증권 Open API 키를 확인하세요.")
            quote = TossPaperFeed(TossClient(credentials)).quote(args.symbol)
            outcome = check_paper_quote(
                settings.data_root, settings.paper, quote, replay=args.replay
            )
            print_report(outcome, args.report)
            return 0
        if args.command in ("paper-auto", "paper-live-test"):
            credentials = TossCredentials.load(args.config.resolve().parent.parent)
            if credentials is None:
                raise DataError("프로젝트 .env의 토스증권 Open API 키를 확인하세요.")
            feed = TossPaperFeed(TossClient(credentials))
            if args.command == "paper-auto":
                path = args.report or settings.data_root / "operations/paper-auto-latest.json"
                outcome = run_paper_automation(
                    settings.data_root, settings.paper, feed, path, Event()
                )
                print_report(outcome, path)
                return 0
            outcome = run_live_paper_test(
                settings.data_root, settings.paper, feed, args.symbol, args.session
            )
            path = args.report or settings.data_root / "operations/paper-live-test-latest.json"
            print_report(outcome, path)
            return 0 if outcome["outcome"] == "passed" else 2
        if args.command == "paper-restore":
            outcome = restore_paper_check(
                settings.data_root, settings.paper, args.run_id, replay=args.replay
            )
            print_report(outcome, args.report)
            return 0
        if args.command == "init-state":
            initialize_state(settings)
    except (
        ConfigurationError,
        DataError,
        PaperError,
        StateError,
        OSError,
        ValueError,
        sqlite3.Error,
    ) as error:
        if getattr(args, "report", None) is not None:
            with suppress(OSError):
                print_report({"error": str(error)}, args.report)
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


def print_report(report: dict[str, object], path: Path | None) -> None:
    if path is not None:
        atomic_json(path, report)
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
