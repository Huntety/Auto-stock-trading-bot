import json
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import pyarrow.parquet as pq  # type: ignore[import-untyped]
import pytest
from streamlit.testing.v1 import AppTest

from trading_system.application.research_service import ResearchRequest, ResearchService
from trading_system.data.types import KST, DataRow, DataSet, DateSpan
from trading_system.domain.market import Market


def seed(service: ResearchService, observed_at: datetime | None = None) -> list[date]:
    collected = observed_at or datetime(2026, 12, 27, 12, tzinfo=UTC)
    start = collected.astimezone(KST).date() - timedelta(days=110)
    days = [
        start + timedelta(days=index)
        for index in range(110)
        if (start + timedelta(days=index)).weekday() < 5
    ]
    bars: list[DataRow] = [
        {
            "key": day.isoformat(),
            "session": day,
            "available_at": collected,
            "collected_at": collected,
            "source": "fixture",
            "open": Decimal(100 + index),
            "high": Decimal(101 + index),
            "low": Decimal(99 + index),
            "close": Decimal(100 + index),
            "volume": 1000,
        }
        for index, day in enumerate(days)
    ]
    service.repo.upsert(DataSet.RAW_PRICE, "000010", bars)
    for market in Market:
        service.repo.upsert(DataSet.BENCHMARK, market.value, bars)
    service.repo.upsert(
        DataSet.DETAILS,
        "000010",
        [
            {
                "key": "000010",
                "session": collected.astimezone(KST).date(),
                "source": "fixture",
                "available_at": collected,
                "collected_at": collected,
                "name": "Sample",
                "market": "KOSPI",
                "status": "ACTIVE",
            }
        ],
    )
    return days


def test_observation_preview_and_label_parquet_are_written_separately(tmp_path: Path) -> None:
    service = ResearchService(tmp_path)
    days = seed(service)
    request = ResearchRequest(
        "000010",
        DateSpan(days[-20], days[-1]),
        DataSet.RAW_PRICE,
        (3, 5, 10),
        ("price", "flow", "cross_section"),
        time(20),
        datetime(2026, 12, 30, 10, tzinfo=UTC),
        True,
        False,
    )
    result = service.calculate(request)
    assert len(result.features) == 20
    assert result.features[-1].values["return_60d"] is not None
    assert result.features[-1].values["foreigner_net_share_ratio"] is None
    assert result.labels[0].absolute_return > 0
    assert result.labels[0].alpha_return == pytest.approx(0.0)
    assert result.labels[0].rank_grade is None
    assert not result.training

    output = service.save(result, request)
    assert output.parent.name == "preview"
    assert pq.read_table(output / "features.parquet").num_rows == len(result.features)
    assert pq.read_table(output / "labels.parquet").num_rows == len(result.labels)
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    assert not manifest["training"]


def test_exe_page_calculates_and_shows_research_preview(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = Path(__file__).resolve().parents[2]
    monkeypatch.chdir(project)
    monkeypatch.setenv("STOCK_TRADING_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("STOCK_TRADING_HOME", str(tmp_path))
    seed(ResearchService(tmp_path), datetime.now(UTC) - timedelta(minutes=1))
    app = AppTest.from_file(str(project / "dashboard.py"), default_timeout=20).run()
    app.sidebar.radio(key="navigation").set_value("특징 분석").run()
    mode = next(widget for widget in app.radio if widget.label == "특징 가격 시점")
    mode.set_value("불러온 일봉 미리보기")
    submit = next(widget for widget in app.button if widget.label == "특징과 라벨 계산")
    submit.click().run()
    assert not app.exception
    count = next(metric for metric in app.metric if metric.label == "절대수익률 라벨")
    assert int(count.value) > 0
    assert len(app.get("vega_lite_chart")) == 1
