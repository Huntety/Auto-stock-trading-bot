from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from backtest_fixtures import CODE, seed_backtest
from model_fixtures import DAYS

from trading_system.application.backtest_service import BacktestService
from trading_system.data.model_store import write_json
from trading_system.data.types import DataError
from trading_system.domain.backtest import BacktestPolicy, BacktestRequest, Strategy


def save_signal(service: BacktestService, model: str, *, preview: bool) -> str:
    with service.models.new_run("predictions") as (key, path):
        write_json(
            path / "manifest.json",
            {
                "schema": 1,
                "id": key,
                "family": "stocks",
                "model_id": model,
                "created_at": datetime.now(UTC),
                "session": DAYS[40],
                "source": {
                    "preview": preview,
                    "complete_universe": True,
                    "signal_time_kst": "18:00:00",
                },
                "rows": [
                    {"symbol": CODE, "market": "KOSPI", "rank_score": 1.5, "returns": {"5": 0.02}}
                ],
            },
        )
    return key


def test_saved_backtest_uses_only_eligible_model_predictions(tmp_path: Path) -> None:
    seed_backtest(tmp_path)
    service = BacktestService(tmp_path)
    request = BacktestRequest(DAYS[39], DAYS[54], 10_000_000, Strategy.MODEL, BacktestPolicy())
    with service.models.new_run("experiments") as (key, path):
        metadata: dict[str, Any] = {
            "schema": 1,
            "id": key,
            "family": "stocks",
            "predict_after": DAYS[38],
            "source": {"signal_time_kst": "18:00:00"},
        }
        write_json(path / "manifest.json", metadata)
    save_signal(service, key, preview=True)
    indices = service.indices()
    with pytest.raises(DataError, match="검증 예측이 없습니다"):
        service.run(request, [], key, indices)
    verified = save_signal(service, key, preview=False)
    save_signal(service, key, preview=True)
    result = service.run(request, [], key, indices)
    assert result["prediction_runs"] == [verified]
    assert result["orders"][0]["session"] == DAYS[41].isoformat()
    assert result["metrics"]["fills"] == 2
    assert result["metrics"]["fees"] > 0 and result["metrics"]["slippage"] > 0
    assert result["benchmarks"]["KOSPI"]
    assert (tmp_path / "backtest/runs" / f"{result['id']}.json").is_file()


def test_dated_tax_rates_apply_to_sell_execution_date(tmp_path: Path) -> None:
    seed_backtest(tmp_path)
    service = BacktestService(tmp_path)
    service.inputs.mkdir()
    (service.inputs / "sell_tax.csv").write_text(
        f"effective_on,market,sell_tax_bps\n{DAYS[31]},KOSPI,30\n{DAYS[33]},KOSPI,50\n",
        encoding="utf-8",
    )
    request = BacktestRequest(
        DAYS[30], DAYS[34], 10_000_000, Strategy.EQUAL, BacktestPolicy(holding_days=2, tax_bps=1)
    )
    result = service.run(request, [CODE], None, service.indices())
    sell = next(row for row in result["orders"] if row["order"]["request"]["side"] == "SELL")
    assert sell["session"] == DAYS[33].isoformat()
    assert int(sell["tax"]) == round(float(sell["price"]) * sell["filled"] * 0.005)
    assert len(result["tax_schedule"]["KOSPI"]) == 2
