from os import environ
from pathlib import Path

import streamlit as st

from trading_system.application.backtest_service import BacktestService
from trading_system.application.demo_dashboard import (
    DEMO_DATE,
    DemoDashboard,
)
from trading_system.application.demo_jobs import (
    DemoJobs,
    JobKind,
)
from trading_system.application.model_service import ModelService
from trading_system.application.validation_service import ValidationService
from trading_system.domain.market import Market
from trading_system.domain.trading import RunMode
from trading_system.infrastructure.settings import ConfigurationError
from trading_system.ui.backtest import backtest_screen
from trading_system.ui.components import (
    job_panel,
    show_table,
)
from trading_system.ui.live import live_screen
from trading_system.ui.market_data import live_data
from trading_system.ui.models import model_training_screen, prediction_monitor_screen
from trading_system.ui.overview import overview_screen
from trading_system.ui.paper import paper_screen
from trading_system.ui.research import feature_screen
from trading_system.ui.universe import universe_screen
from trading_system.ui.validation import validation_screen


def market_filter(key: str) -> Market | None:
    selected = st.selectbox("시장", ("전체", Market.KOSPI.value, Market.KOSDAQ.value), key=key)
    return None if selected == "전체" else Market(selected)


def overview(service: DemoDashboard, _jobs: DemoJobs) -> None:
    try:
        settings = service.settings()
    except (ConfigurationError, OSError) as error:
        st.error(f"설정을 불러오지 못했습니다. {error}")
        return
    root = Path(environ.get("STOCK_TRADING_DATA_ROOT", str(settings.data_root)))
    home = Path(environ.get("STOCK_TRADING_HOME", str(service.config_path.resolve().parent.parent)))
    overview_screen(root, home)


def data_manager(service: DemoDashboard, jobs: DemoJobs) -> None:
    source = st.radio("데이터 출처", ("토스증권", "Mock"), key="data-source", horizontal=True)
    if source == "토스증권":
        try:
            settings = service.settings()
        except (ConfigurationError, OSError) as error:
            st.error(f"설정을 불러오지 못했습니다. {error}")
            return
        live_data(service.config_path, settings.data_root)
        return

    st.markdown(":blue-badge[MOCK]")
    market = market_filter("data-market")
    stocks = service.universe(market)
    one, two, three = st.columns(3)
    one.metric("예시 종목", f"{len(stocks)}개")
    two.metric("관측 종료일", DEMO_DATE.isoformat())
    three.metric("외부 수집", "연결 대기")
    with st.container(border=True):
        st.subheader("수집 진행 예시")
        job_panel(jobs, JobKind.COLLECTION)
    st.subheader("가격·수급 예시")
    show_table(
        [
            {
                "코드": stock.symbol,
                "시장": stock.market,
                "종목": stock.name,
                "종가": f"₩{stock.close:,}",
                "외국인 순매수 예시": f"₩{stock.flow:+,}",
                "출처": "Mock",
            }
            for stock in stocks
        ]
    )
    st.caption("결측 및 오류 집계는 실제 데이터 공급자 연동 단계에서 생성됩니다.")


def universe_monitor(service: DemoDashboard, _jobs: DemoJobs) -> None:
    try:
        settings = service.settings()
    except (ConfigurationError, OSError) as error:
        st.error(f"설정을 불러오지 못했습니다. {error}")
        return
    universe_screen(service.config_path, settings.data_root, settings.universe)


def feature_analysis(service: DemoDashboard, _jobs: DemoJobs) -> None:
    try:
        settings = service.settings()
    except (ConfigurationError, OSError) as error:
        st.error(f"설정을 불러오지 못했습니다. {error}")
        return
    feature_screen(service.config_path, settings.data_root, settings.strategy.horizons)


def model_training(service: DemoDashboard, _jobs: DemoJobs) -> None:
    try:
        settings = service.settings()
    except (ConfigurationError, OSError) as error:
        st.error(f"설정을 불러오지 못했습니다. {error}")
        return
    root = Path(environ.get("STOCK_TRADING_DATA_ROOT", str(settings.data_root)))
    model_training_screen(ModelService(root, settings.models), settings.strategy.horizons)


def prediction_monitor(service: DemoDashboard, _jobs: DemoJobs) -> None:
    try:
        settings = service.settings()
    except (ConfigurationError, OSError) as error:
        st.error(f"설정을 불러오지 못했습니다. {error}")
        return
    root = Path(environ.get("STOCK_TRADING_DATA_ROOT", str(settings.data_root)))
    prediction_monitor_screen(ModelService(root, settings.models))


def backtest(service: DemoDashboard, _jobs: DemoJobs) -> None:
    try:
        settings = service.settings()
    except (ConfigurationError, OSError) as error:
        st.error(f"설정을 불러오지 못했습니다. {error}")
        return
    root = Path(environ.get("STOCK_TRADING_DATA_ROOT", str(settings.data_root)))
    backtest_screen(BacktestService(root), settings.backtest)


def validation(service: DemoDashboard, _jobs: DemoJobs) -> None:
    try:
        settings = service.settings()
    except (ConfigurationError, OSError) as error:
        st.error(f"설정을 불러오지 못했습니다. {error}")
        return
    root = Path(environ.get("STOCK_TRADING_DATA_ROOT", str(settings.data_root)))
    validation_screen(
        ValidationService(root, settings.models, settings.backtest), settings.strategy.horizons
    )


def paper_trading(service: DemoDashboard, _jobs: DemoJobs) -> None:
    try:
        settings = service.settings()
    except (ConfigurationError, OSError) as error:
        st.error(f"설정을 불러오지 못했습니다. {error}")
        return
    root = Path(environ.get("STOCK_TRADING_DATA_ROOT", str(settings.data_root)))
    home = Path(environ.get("STOCK_TRADING_HOME", str(service.config_path.resolve().parent.parent)))
    paper_screen(root, home, settings.paper)


def live_trading(service: DemoDashboard, _jobs: DemoJobs) -> None:
    try:
        settings = service.settings()
    except (ConfigurationError, OSError) as error:
        st.error(f"설정을 불러오지 못했습니다. {error}")
        return
    root = Path(environ.get("STOCK_TRADING_DATA_ROOT", str(settings.data_root)))
    home = Path(environ.get("STOCK_TRADING_HOME", str(service.config_path.resolve().parent.parent)))
    live_screen(root, home)


def system_settings(service: DemoDashboard, _jobs: DemoJobs) -> None:
    try:
        settings = service.settings()
    except (ConfigurationError, OSError) as error:
        st.error(f"설정을 불러오지 못했습니다. {error}")
        return
    mode = settings.mode
    strategy = settings.strategy
    cells = st.columns(3)
    cells[0].metric("현재 CLI 모드", mode.value)
    cells[1].metric("예측 기간", " / ".join(map(str, strategy.horizons)))
    cells[2].metric("보유 기간", f"{strategy.min_holding_days}–{strategy.max_holding_days}일")
    st.caption(f"config.yaml · 상태 경로 {settings.state_path}")
    with st.form("preview-settings"):
        st.subheader("YAML 변경 미리보기")
        st.caption(
            "생성된 YAML을 복사할 수 있습니다. 미리보기는 사이트의 설정을 저장하지 않습니다."
        )
        a, b, c = st.columns(3)
        modes = (RunMode.BACKTEST, RunMode.PAPER)
        selected = a.selectbox("모드 미리보기", modes, index=modes.index(mode))
        minimum = b.number_input(
            "최소 보유일", min_value=1, value=strategy.min_holding_days, step=1
        )
        maximum = c.number_input(
            "최대 보유일", min_value=1, value=strategy.max_holding_days, step=1
        )
        if st.form_submit_button("YAML 생성", type="primary"):
            try:
                preview = service.preview_settings(settings, selected, minimum, maximum)
            except ValueError as error:
                st.session_state.pop("yaml_preview", None)
                st.error(str(error))
            else:
                st.session_state["yaml_preview"] = preview
    if "yaml_preview" in st.session_state:
        st.code(st.session_state["yaml_preview"], language="yaml")
