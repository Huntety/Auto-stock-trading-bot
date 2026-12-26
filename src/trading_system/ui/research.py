from datetime import UTC, datetime, time, timedelta
from os import environ
from pathlib import Path
from statistics import correlation, fmean

import streamlit as st

from trading_system.application.collection import CollectionStatus
from trading_system.application.research_service import (
    ResearchRequest,
    ResearchResult,
    ResearchService,
)
from trading_system.data.toss_http import TossCredentials
from trading_system.data.types import KST, DataError, DataSet, DateSpan
from trading_system.ui.components import ACCENT, TableRow, line_chart, show_table
from trading_system.ui.market_data import local_collector

GROUPS = {
    "price": "가격·추세",
    "volatility": "변동성",
    "liquidity": "거래량·유동성",
    "flow": "투자자 수급",
    "cross_section": "시장·횡단면",
    "macro": "거시경제",
}
BASES = {DataSet.RAW_PRICE: "원주가", DataSet.ADJUSTED_PRICE: "수정주가"}


def feature_screen(config_file: Path, data_root: Path, horizons: tuple[int, ...]) -> None:
    root = Path(environ.get("STOCK_TRADING_DATA_ROOT", str(data_root)))
    home = Path(environ.get("STOCK_TRADING_HOME", str(config_file.resolve().parent.parent)))
    service = ResearchService(root)
    st.markdown(":green-badge[TOSS · 실제 시계열]")
    benchmark_panel(service, home)
    basis = st.selectbox(
        "가격 기준", tuple(BASES), format_func=BASES.__getitem__, key="feature-basis"
    )
    symbols = service.repo.keys(basis)
    if not symbols:
        st.info("데이터 관리에서 해당 가격 기준의 종목 일봉을 먼저 수집하세요.")
        return
    with st.form("research-form"):
        today = datetime.now(KST).date()
        left, right, clock = st.columns(3)
        start = left.date_input("신호 시작일", today - timedelta(days=30), max_value=today)
        end = right.date_input("신호 종료일", today - timedelta(days=1), max_value=today)
        signal = clock.time_input("신호 시각 (KST)", time(21, 0))
        universe = st.checkbox("검증된 월별 유니버스 사용")
        symbol = st.selectbox("표시할 종목", symbols, key="feature-live-symbol")
        mode = st.radio("특징 가격 시점", ("시점 검증", "불러온 일봉 미리보기"), horizontal=True)
        selected = st.multiselect(
            "특징 그룹", tuple(GROUPS), default=tuple(GROUPS), format_func=GROUPS.__getitem__
        )
        run = st.form_submit_button("특징과 라벨 계산", type="primary")
    if run and start is not None and end is not None and signal is not None:
        st.session_state.pop("research-run", None)
        try:
            request = ResearchRequest(
                symbol,
                DateSpan(start, end),
                basis,
                horizons,
                tuple(selected),
                signal,
                datetime.now(UTC),
                mode == "불러온 일봉 미리보기",
                universe,
            )
            with st.spinner("일봉·수급과 지수의 거래일을 정렬하고 있습니다."):
                result = service.calculate(request)
        except (DataError, OSError, ValueError) as error:
            st.error(str(error))
        else:
            st.session_state["research-run"] = (request, result)

    saved = st.session_state.get("research-run")
    if saved is not None:
        request, result = saved
        show_research(service, request, result)


def benchmark_panel(service: ResearchService, home: Path) -> None:
    collector = local_collector(service.repo.root)
    status = collector.status()
    credentials = TossCredentials.load(home)
    with st.expander("KOSPI·KOSDAQ 기준 지수"):
        today = datetime.now(KST).date()
        left, right = st.columns(2)
        start = left.date_input(
            "지수 시작일",
            today - timedelta(days=125),
            max_value=today,
        )
        end = right.date_input("지수 종료일", today - timedelta(days=1), max_value=today)
        capture_close = st.checkbox("오늘 지수 마감 관측 · KST 20:30 이후")
        if credentials is None:
            st.caption("지수를 수집하려면 프로젝트 .env에 토스증권 API 키가 필요합니다.")
        if (
            st.button(
                "지수 수집",
                key="research-benchmark",
                disabled=(credentials is None or status.status is CollectionStatus.RUNNING),
            )
            and credentials is not None
            and start is not None
            and end is not None
        ):
            try:
                collector.start(
                    credentials, benchmark=DateSpan(start, end), capture_close=capture_close
                )
            except DataError as error:
                st.error(str(error))
            else:
                st.rerun()

        @st.fragment(run_every=0.7 if status.status is CollectionStatus.RUNNING else None)
        def progress() -> None:
            latest = collector.status()
            if (
                status.status is CollectionStatus.RUNNING
                and latest.status is not CollectionStatus.RUNNING
            ):
                st.rerun()
            if latest.total:
                st.progress(latest.done / latest.total, text=f"{latest.status} · {latest.current}")
            if latest.errors:
                for message in latest.errors:
                    st.error(message)
            if latest.status is CollectionStatus.RUNNING and st.button(
                "수집 중지", key="research-bench-stop"
            ):
                collector.stop()

        progress()


def show_research(
    service: ResearchService, request: ResearchRequest, result: ResearchResult
) -> None:
    st.caption(
        f"{request.span.start}~{request.span.end} · {BASES[request.price_basis]}"
        f" · 신호 {request.signal_time:%H:%M} KST"
    )
    if request.preview:
        st.warning("미리보기 · 당시 수집 여부가 확인되지 않은 가격·수급 값이 표시될 수 있습니다.")
    elif not result.features:
        st.info("신호 시각까지 수집이 완료된 종목 일봉이 없어 시점 검증 특징이 비어 있습니다.")
    one, two, three = st.columns(3)
    one.metric("특징 행", len(result.features))
    two.metric("절대수익률 라벨", len(result.labels))
    three.metric("순위 등급 라벨", sum(label.rank_grade is not None for label in result.labels))
    feature_tab, label_tab = st.tabs(("특징", "정답 라벨"))
    with feature_tab:
        show_features(request.symbol, result)
    with label_tab:
        show_labels(request.symbol, result)
    if st.button("특징·라벨을 Parquet으로 저장", disabled=not (result.features or result.labels)):
        try:
            path = service.save(result, request)
        except (DataError, OSError) as error:
            st.error(str(error))
        else:
            st.success(f"저장 완료 · {path}")


def show_features(symbol: str, result: ResearchResult) -> None:
    features = [row for row in result.features if row.symbol == symbol]
    names = sorted(
        {name for row in features for name, value in row.values.items() if value is not None}
    )
    if not names:
        st.info("표시할 특징이 없습니다. 관측 기간과 수집 시각을 확인하세요.")
        return
    metric = st.selectbox("특징 열", names, key="research-metric")
    points: list[TableRow] = [
        {"날짜": row.session.isoformat(), "구분": metric, "값": value}
        for row in features
        if (value := row.values.get(metric)) is not None
    ]
    line_chart(points, title=metric, colors={metric: ACCENT}, axis_format=",.4~f")
    values = [float(point["값"]) for point in points]
    columns = st.columns(3)
    columns[0].metric("유효 관측", len(values))
    columns[1].metric("평균", f"{fmean(values):,.4g}")
    columns[2].metric("결측", len(features) - len(values))
    peers = [name for name in names if name != metric]
    if peers:
        other = st.selectbox("상관계수 비교", peers)
        paired = [
            (first, second)
            for row in features
            if (first := row.values.get(metric)) is not None
            and (second := row.values.get(other)) is not None
        ]
        if len(paired) > 1:
            a, b = zip(*paired, strict=True)
            if len(set(a)) > 1 and len(set(b)) > 1:
                st.caption(f"피어슨 상관계수 {correlation(a, b):+.3f} · 공통 관측 {len(paired)}건")
    show_table([{"거래일": point["날짜"], "값": point["값"]} for point in reversed(points)])


def show_labels(symbol: str, result: ResearchResult) -> None:
    rows = [row for row in result.labels if row.symbol == symbol]
    show_table(
        [
            {
                "신호일": str(row.signal_session),
                "진입일": str(row.entry_session),
                "청산일": str(row.exit_session),
                "보유 거래일": row.horizon,
                "절대수익률": f"{row.absolute_return:+.2%}",
                "벤치마크": f"{row.benchmark_return:+.2%}"
                if row.benchmark_return is not None
                else "—",
                "초과수익률": f"{row.alpha_return:+.2%}" if row.alpha_return is not None else "—",
                "순위 등급": str(row.rank_grade) if row.rank_grade is not None else "—",
            }
            for row in rows
        ],
        empty="진입일과 청산일 시가가 모두 관측된 라벨이 없습니다.",
    )
    st.caption(
        "순위 등급은 같은 신호일과 보유 기간에 유니버스 전체의 초과수익률이 있을 때 표시됩니다."
    )
