from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from trading_system.data.repository import ParquetRepository
from trading_system.data.types import DataSet

PROJECT = Path(__file__).resolve().parents[2]


def test_market_data_page_shows_local_real_dataset_without_auth(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(PROJECT)
    monkeypatch.setenv("STOCK_TRADING_HOME", str(tmp_path))
    monkeypatch.setenv("STOCK_TRADING_DATA_ROOT", str(tmp_path))
    monkeypatch.delenv("TOSS_CLIENT_ID", raising=False)
    monkeypatch.delenv("TOSS_CLIENT_SECRET", raising=False)
    repo = ParquetRepository(tmp_path / "toss")
    session = date(2024, 1, 3)
    now = datetime.now(UTC)
    repo.upsert(
        DataSet.RAW_PRICE,
        "DEMO01",
        [
            {
                "key": session.isoformat(),
                "session": session,
                "collected_at": now,
                "available_at": now,
                "source": "TOSS_OPEN_API",
                "open": Decimal(100),
                "high": Decimal(101),
                "low": Decimal(99),
                "close": Decimal(100),
                "volume": 10,
            }
        ],
    )

    app = AppTest.from_file(str(PROJECT / "dashboard.py"), default_timeout=20).run()
    app.sidebar.radio(key="navigation").set_value("데이터 관리").run()

    assert not app.exception
    assert app.button(key="toss-master").disabled
    assert any("API 키 등록" in notice.value for notice in app.info)
    assert len(app.get("vega_lite_chart")) == 1
    assert str(app.dataframe[0].value.iloc[0]["거래일"]) == session.isoformat()
