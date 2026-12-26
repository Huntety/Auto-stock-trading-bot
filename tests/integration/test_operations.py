import json
from datetime import datetime
from pathlib import Path

from trading_system.application.cli import main
from trading_system.application.paper_checks import check_paper_quote
from trading_system.data.types import KST
from trading_system.domain.paper import PaperPolicy, PaperQuote


def config_for(root: Path) -> Path:
    project = Path(__file__).resolve().parents[2]
    config = root / "config.yaml"
    contents = (project / "configs/config.yaml").read_text(encoding="utf-8")
    config.write_text(contents.replace("../data", "data"), encoding="utf-8")
    return config


def test_data_preparation_reports_missing_months_without_creating_training(tmp_path: Path) -> None:
    config = config_for(tmp_path)
    report = tmp_path / "ready.json"
    result = main(
        [
            "--config",
            str(config),
            "prepare-data",
            "--start",
            "2024-12-31",
            "--end",
            "2025-01-02",
            "--report",
            str(report),
        ]
    )
    assert result == 2
    ready = json.loads(report.read_text(encoding="utf-8"))
    assert ready["outcome"] == "missing-verified-universe"
    assert ready["missing_verified_months"] == ["2024-12-01", "2025-01-01"]
    assert ready["training"] is False
    assert not (tmp_path / "data/research").exists()


def test_old_orderbook_is_rejected_and_replay_restores_cash_and_shares(tmp_path: Path) -> None:
    config = config_for(tmp_path)
    observed = datetime(2025, 1, 3, 15, 0, tzinfo=KST)
    quote = PaperQuote("005930", observed, 50_000, 50_100, 10, 10)
    result = check_paper_quote(tmp_path / "data", PaperPolicy(), quote, replay=True)
    report = json.loads(json.dumps(result, default=str))
    assert report["wall_clock"]["outcome"] == "stale-rejected"
    assert report["wall_clock"]["balance"]["fill_count"] == 0
    assert report["wall_clock"]["balance"]["cash"] == 10_000_000
    replay = report["replay"]
    assert replay["outcome"] == "round-trip"
    assert replay["reconciled_after_reopen"] is True
    assert {fill["side"] for fill in replay["balance"]["fills"]} == {"BUY", "SELL"}
    assert replay["balance"]["account"]["positions"][0]["quantity"] == 1

    recovery = tmp_path / "recovery.json"
    assert (
        main(
            [
                "--config",
                str(config),
                "paper-restore",
                report["run_id"],
                "--replay",
                "--report",
                str(recovery),
            ]
        )
        == 0
    )
    restored = json.loads(recovery.read_text(encoding="utf-8"))
    assert restored == replay["balance"]
    assert not (tmp_path / "data/paper").exists()


def test_fresh_orderbook_fills_at_wall_clock_without_replay(tmp_path: Path) -> None:
    quote = PaperQuote("005930", datetime.now(KST), 50_000, 50_100, 10, 10)
    result = check_paper_quote(tmp_path, PaperPolicy(), quote, replay=False)
    report = json.loads(json.dumps(result, default=str))
    assert report["wall_clock"]["outcome"] == "round-trip"
    assert report["wall_clock"]["balance"]["fill_count"] == 2
    assert "replay" not in report
