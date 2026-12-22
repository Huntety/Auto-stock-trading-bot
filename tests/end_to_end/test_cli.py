import os
import subprocess
import sys
from pathlib import Path


def test_cli_checks_config_then_initializes_state(tmp_path: Path) -> None:
    project = Path(__file__).resolve().parents[2]
    config = tmp_path / "config.yaml"
    contents = (project / "configs/config.yaml").read_text(encoding="utf-8")
    config.write_text(contents.replace("../data", "test-data"), encoding="utf-8")
    args = [sys.executable, str(project / "main.py"), "--config", str(config)]
    environment = {**os.environ, "PYTHONIOENCODING": "cp949"}

    check = subprocess.run(
        [*args, "check"],
        cwd=tmp_path,
        capture_output=True,
        encoding="cp949",
        env=environment,
        check=True,
    )
    assert "Mode: BACKTEST" in check.stdout
    assert "Holding period: 3-10 sessions" in check.stdout
    assert not (tmp_path / "test-data").exists()

    initialized = subprocess.run(
        [*args, "init-state"],
        cwd=tmp_path,
        capture_output=True,
        encoding="cp949",
        env=environment,
        check=True,
    )
    assert "State ready" in initialized.stdout
    assert (tmp_path / "test-data" / "backtest" / "state.sqlite3").is_file()

    config.write_text(contents.replace("BACKTEST", "LIVE"), encoding="utf-8")
    rejected = subprocess.run(
        [*args, "init-state"],
        cwd=tmp_path,
        capture_output=True,
        encoding="cp949",
        env=environment,
        check=False,
    )
    assert rejected.returncode == 1
    assert "mode must be BACKTEST or PAPER" in rejected.stderr
    assert not (tmp_path / "test-data" / "live").exists()
