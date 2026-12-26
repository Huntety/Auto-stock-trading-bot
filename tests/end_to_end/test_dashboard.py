from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

import pytest
from backtest_fixtures import seed_backtest
from streamlit.testing.v1 import AppTest

from trading_system.application.demo_jobs import DemoJobs, JobKind, JobStatus
from trading_system.application.paper_automation import PaperAutomation, automation_path
from trading_system.data.model_store import read_json
from trading_system.data.public_universe import CACHE, price_cache_path
from trading_system.data.repository import ParquetRepository
from trading_system.data.types import KST, DataRow, DataSet
from trading_system.data.universe_files import UniverseStore, atomic_json
from trading_system.domain.market import Market, TradingStatus
from trading_system.domain.paper import PaperPolicy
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
        "대시보드": "실제 시장 데이터",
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


def test_overview_shows_empty_market_when_prices_have_not_been_collected(app: AppTest) -> None:
    assert [item.label for item in app.metric] == [
        "KOSPI",
        "KOSDAQ",
        "월별 유니버스",
        "정식 학습 자료",
    ]
    assert not app.get("vega_lite_chart")
    assert any("종목 일봉을 수집" in item.value for item in app.info)
    assert all("MOCK" not in item.value for item in app.markdown)


def test_overview_switches_between_saved_toss_and_portal_stocks(
    app: AppTest, tmp_path: Path
) -> None:
    days = (date(2026, 12, 22), date(2026, 12, 23))
    first, last = days
    repo = ParquetRepository(tmp_path / "toss")
    rows: list[DataRow] = [
        {
            "key": day.isoformat(),
            "session": day,
            "source": "fixture",
            "available_at": datetime.combine(day, time(20), KST),
            "collected_at": datetime.combine(day, time(20), KST),
            "open": Decimal(value),
            "high": Decimal(value + 100),
            "low": Decimal(value - 100),
            "close": Decimal(value + 30),
            "volume": 1000,
        }
        for day, value in zip(days, (123_000, 124_000), strict=True)
    ]
    repo.upsert(DataSet.RAW_PRICE, "005930", rows)
    for market in Market:
        repo.upsert(DataSet.BENCHMARK, market.value, rows)
    store = UniverseStore(tmp_path / "universe")
    store.save(
        UniverseSnapshot(
            first.replace(day=1),
            date(2026, 11, 30),
            date(2026, 11, 3),
            "fixture",
            True,
            UniversePolicy(),
            (
                UniverseRow(Market.KOSPI, "005930", "삼성전자", UniverseReason.SELECTED),
                UniverseRow(Market.KOSDAQ, "247540", "에코프로비엠", UniverseReason.SELECTED),
            ),
        )
    )
    for day in days:
        atomic_json(
            price_cache_path(store.root / CACHE, day),
            [
                {
                    "basDt": day.strftime("%Y%m%d"),
                    "srtnCd": "247540",
                    "mrktCtg": "KOSDAQ",
                    "mkp": "87000",
                    "hipr": "89000",
                    "lopr": "86000",
                    "clpr": "88000",
                    "trqu": "100",
                    "trPrc": "8700000",
                }
            ],
        )
    app.run()
    assert not app.exception
    assert len(app.get("vega_lite_chart")) == 2
    assert app.selectbox(key="overview-stock").value == "005930"
    assert any(f"{last} 종가 · 124,030원" in item.value for item in app.caption)
    app.selectbox(key="overview-stock").select("247540").run()
    assert not app.exception
    assert app.selectbox(key="overview-source-247540").value == "공공데이터포털"
    assert any(f"{last} 종가 · 88,000원" in item.value for item in app.caption)
    assert list(app.dataframe[0].value["코드"]) == ["247540"]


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


def test_auto_paper_screen_arms_a_rule_without_placing_an_immediate_order(
    app: AppTest, tmp_path: Path
) -> None:
    app.sidebar.radio(key="navigation").set_value("모의투자").run()
    app.radio(key="paper-source").set_value("토스증권 자동 모의투자").run()
    app.number_input(key="paper-rule-price").set_value(50_000)
    app.button(key="paper-rule-arm").click().run()
    assert not app.exception
    automation = PaperAutomation(automation_path(tmp_path), PaperPolicy())
    (rule,) = automation.rules()
    assert not rule.canceled and rule.price == 50_000 and rule.symbol == "005930"
    assert automation.broker.order(rule.order_id) is None
    app.button(key="paper-rule-cancel").click().run()
    assert not app.exception
    assert automation.rules()[0].canceled


def test_settings_preview_preserves_project_config(app: AppTest) -> None:
    config = PROJECT / "configs/config.yaml"
    original = config.read_bytes()
    app.sidebar.radio(key="navigation").set_value("시스템 설정").run()
    app.number_input[0].set_value(8)
    app.button[0].click().run()

    assert not app.exception
    assert "min_holding_days: 8" in app.code[0].value
    assert config.read_bytes() == original
