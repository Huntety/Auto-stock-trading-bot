from collections.abc import Callable
from os import environ
from pathlib import Path
from typing import cast

import streamlit as st

from trading_system.application.demo_dashboard import DEMO_DATE, DemoDashboard
from trading_system.application.demo_jobs import DemoJobs
from trading_system.ui import pages

STYLE = """
<style>
.block-container { max-width: 1500px; padding-top: 2.6rem; padding-bottom: 3rem; }
[data-testid="stSidebar"] { border-right: 1px solid #253347; }
[data-testid="stSidebar"] [role="radiogroup"] { gap: .18rem; }
[data-testid="stSidebar"] [role="radiogroup"] > label {
  margin: 0; padding: .42rem .55rem; border-radius: 7px; border: 1px solid transparent;
}
[data-testid="stSidebar"] [role="radiogroup"] > label:has(input:checked) {
  background: #192c41; border-color: #2a4a61;
}
[data-testid="stSidebar"] [data-testid="stVerticalBlock"] { gap: .65rem; }
[data-testid="stMetric"] {
  background: #121c2b; border: 1px solid #28374c; border-radius: 10px; padding: 13px 15px;
}
[data-testid="stMetricLabel"] { color: #adbbcc; }
[data-testid="stMetricValue"] { font-variant-numeric: tabular-nums; }
[data-testid="stHeadingWithActionElements"] h1 { font-size: clamp(1.9rem, 3vw, 2.65rem); }
[data-testid="stHeadingWithActionElements"] h2 { font-size: 1.37rem; }
[data-testid="stHeadingWithActionElements"] h3 { font-size: 1.06rem; }
[data-testid="stLayoutWrapper"]:has(> [data-testid="stVerticalBlockBorderWrapper"]) {
  border-radius: 10px;
}
@media (max-width: 600px) {
  .block-container { padding-top: 2.1rem; }
}
</style>
"""

type PageRenderer = Callable[[DemoDashboard, DemoJobs], None]
PAGES: dict[str, PageRenderer] = {
    "대시보드": pages.overview,
    "데이터 관리": pages.data_manager,
    "종목 유니버스": pages.universe_monitor,
    "특징 분석": pages.feature_analysis,
    "모델 학습": pages.model_training,
    "예측 모니터": pages.prediction_monitor,
    "백테스트": pages.backtest,
    "검증·비교": pages.validation,
    "모의투자": pages.paper_trading,
    "실전 거래": pages.live_trading,
    "시스템 설정": pages.system_settings,
}

DATA_PAGES = {
    "데이터 관리",
    "종목 유니버스",
    "특징 분석",
    "모델 학습",
    "예측 모니터",
    "백테스트",
    "검증·비교",
}
MODE_LABELS = {"모의투자": "PAPER", "실전 거래": "LIVE"}


def run() -> None:
    st.set_page_config(
        page_title="국내 주식 트레이딩", layout="wide", initial_sidebar_state="expanded"
    )
    st.html(STYLE)
    config_file = environ.get("STOCK_TRADING_CONFIG", "configs/config.yaml")
    service = DemoDashboard(Path(config_file))
    if "demo_jobs" not in st.session_state:
        st.session_state["demo_jobs"] = DemoJobs()
    jobs = cast(DemoJobs, st.session_state["demo_jobs"])

    with st.sidebar:
        st.subheader("국내 주식 트레이딩")
        page = st.radio("화면 이동", tuple(PAGES), key="navigation", label_visibility="collapsed")
        st.divider()
        if page not in DATA_PAGES:
            st.caption(f"Mock 예시 기준일 {DEMO_DATE:%Y.%m.%d} · KST")

    mode = MODE_LABELS.get(page)
    if mode is not None:
        st.markdown(f":blue-badge[MOCK] :gray-badge[{mode}]")
    elif page not in DATA_PAGES:
        st.markdown(":blue-badge[MOCK]")
    st.title(page)
    PAGES[page](service, jobs)
