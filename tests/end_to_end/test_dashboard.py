from datetime import date
from pathlib import Path

import pytest
from backtest_fixtures import seed_backtest
from streamlit.testing.v1 import AppTest

from trading_system.application.demo_jobs import DemoJobs, JobKind, JobStatus
from trading_system.data.model_store import read_json
from trading_system.data.universe_files import UniverseStore
from trading_system.domain.market import Market, TradingStatus
from trading_system.domain.universe import (
    UniversePolicy,
    UniverseReason,
    UniverseRow,
    UniverseSnapshot,
)

PROJECT = Path(__file__).resolve().parents[2]


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> AppTest:
    monkeypatch.chdir(PROJECT)
    monkeypatch.setenv("STOCK_TRADING_DATA_ROOT", str(tmp_path))
    return AppTest.from_file(str(PROJECT / "dashboard.py"), default_timeout=20).run()


@pytest.mark.parametrize(
    "page",
    [
        "대시보드",
        "데이터 관리",
        "종목 유니버스",
        "특징 분석",
        "모델 학습",
        "예측 모니터",
        "백테스트",
        "검증·비교",
        "모의투자",
        "실전 거래",
        "시스템 설정",
    ],
)
def test_all_pages_open_with_source_label(app: AppTest, page: str) -> None:
    app.sidebar.radio(key="navigation").set_value(page).run()

    assert len(app.exception) == 0
    assert app.title[0].value == page
    badge = {
        "데이터 관리": "TOSS",
        "종목 유니버스": "월별 유니버스",
        "특징 분석": "TOSS",
        "모델 학습": "연구 모델",
        "예측 모니터": "연구 예측",
        "백테스트": "이벤트 백테스트",
        "검증·비교": "연구 검증",
        "모의투자": "가상 계좌",
        "실전 거래": "조회 전용",
    }.get(page, "MOCK")
    assert any(badge in item.value for item in app.markdown)


def test_overview_loads_metrics_chart_and_tables(app: AppTest) -> None:
    assert [item.label for item in app.metric] == [
        "총자산",
        "가용 현금",
        "누적 수익률",
        "보유 종목",
    ]
    assert len(app.get("vega_lite_chart")) == 1
    assert len(app.dataframe) == 2


def test_monthly_filters_show_inclusion_and_removal_reasons(
    app: AppTest,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("STOCK_TRADING_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("STOCK_TRADING_HOME", str(tmp_path))
    store = UniverseStore(tmp_path / "universe")
    policy = UniversePolicy()
    included = UniverseRow(
        Market.KOSDAQ, "000010", "Alpha", UniverseReason.SELECTED, 1, 200, 120, TradingStatus.ACTIVE
    )
    excluded = UniverseRow(
        Market.KOSDAQ, "000020", "Beta", UniverseReason.WATCHLIST, status=TradingStatus.WATCHLIST
    )
    removed = UniverseRow(Market.KOSDAQ, "000020", "Beta", UniverseReason.SELECTED)
    store.save(
        UniverseSnapshot(
            date(2026, 12, 1),
            date(2026, 11, 30),
            date(2026, 11, 3),
            "fixture",
            False,
            policy,
            (included, excluded),
        )
    )
    store.save(
        UniverseSnapshot(
            date(2026, 11, 1),
            date(2026, 10, 30),
            date(2026, 10, 2),
            "fixture",
            False,
            policy,
            (removed,),
        )
    )
    app.sidebar.radio(key="navigation").set_value("종목 유니버스").run()
    assert not app.exception
    assert len(app.dataframe[0].value) == 2
    picker = next(item for item in app.selectbox if item.label == "보기")
    picker.select("제외").run()
    table = app.dataframe[0].value
    assert list(table["전월 대비"]) == ["편출"]
    assert list(table["사유"]) == ["관리종목"]


def test_collection_can_be_started_and_canceled(app: AppTest) -> None:
    jobs = DemoJobs(clock=lambda: 10.0)
    app.session_state["demo_jobs"] = jobs
    app.sidebar.radio(key="navigation").set_value("데이터 관리").run()
    app.radio(key="data-source").set_value("Mock").run()
    app.button(key="collection-start").click().run()

    assert app.button(key="collection-start").disabled
    assert not app.button(key="collection-stop").disabled
    app.button(key="collection-stop").click().run()
    assert not app.exception
    assert jobs.get(JobKind.COLLECTION).status is JobStatus.CANCELED


def test_completed_backtest_displays_metrics_and_charts(
    app: AppTest,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    seed_backtest(tmp_path)
    monkeypatch.setenv("STOCK_TRADING_DATA_ROOT", str(tmp_path))
    app.sidebar.radio(key="navigation").set_value("백테스트").run()
    assert not app.button(key="backtest-run").disabled
    app.number_input(key="backtest-slip").set_value(25.0)
    app.button(key="backtest-run").click().run()
    assert not app.exception
    assert len(app.get("vega_lite_chart")) == 2
    assert "최대 낙폭" in [item.label for item in app.metric]
    (report,) = (tmp_path / "backtest/runs").glob("*.json")
    saved = read_json(report)
    assert saved["request"]["policy"]["slippage_bps"] == 25.0
    assert saved["metrics"]["fills"] > 0 and saved["metrics"]["slippage"] > 0


def test_live_controls_are_inactive(app: AppTest) -> None:
    app.sidebar.radio(key="navigation").set_value("실전 거래").run()

    assert any("LIVE" in item.value for item in app.markdown)
    assert any("비활성화" in message.value for message in app.warning)
    assert app.button(key="live-enable").disabled
    assert not app.button(key="live-stop").disabled
    app.button(key="live-stop").click().run()
    assert app.button(key="live-stop").disabled


def test_settings_preview_preserves_project_config(app: AppTest) -> None:
    config = PROJECT / "configs/config.yaml"
    original = config.read_bytes()
    app.sidebar.radio(key="navigation").set_value("시스템 설정").run()
    app.number_input[0].set_value(8)
    app.button[0].click().run()

    assert not app.exception
    assert "min_holding_days: 8" in app.code[0].value
    assert config.read_bytes() == original
