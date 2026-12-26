import re
from datetime import datetime, timedelta
from os import environ
from pathlib import Path

import streamlit as st

from trading_system.application.collection import CollectionRequest, CollectionStatus, Collector
from trading_system.data.repository import ParquetRepository
from trading_system.data.toss_http import TossCredentials
from trading_system.data.types import KST, DataError, DataSet, DateSpan
from trading_system.domain.market import Market
from trading_system.ui.components import ACCENT, TableRow, line_chart, show_table

LABELS = {
    DataSet.RAW_PRICE: "원주가 일봉",
    DataSet.ADJUSTED_PRICE: "수정주가 일봉",
    DataSet.FLOW: "투자자별 순매수 수량",
    DataSet.MASTER: "시장별 보통주 목록",
    DataSet.DETAILS: "종목 기준정보",
    DataSet.BENCHMARK: "시장 지수 일봉",
}
SERIES = (DataSet.RAW_PRICE, DataSet.ADJUSTED_PRICE, DataSet.FLOW)


@st.cache_resource
def local_collector(root: Path) -> Collector:
    return Collector(ParquetRepository(root))


def live_data(config_file: Path, data_root: Path) -> None:
    home = Path(environ.get("STOCK_TRADING_HOME", str(config_file.resolve().parent.parent)))
    root = Path(environ.get("STOCK_TRADING_DATA_ROOT", str(data_root))) / "toss"
    collector = local_collector(root)
    previous = collector.status()
    is_running = previous.status is CollectionStatus.RUNNING
    credentials = TossCredentials.load(home)
    st.markdown(":green-badge[TOSS · 실제 시장 데이터]")
    st.caption(f"저장 위치 · {root}")
    if credentials is None:
        st.info("API 키 등록 후 수집할 수 있습니다. 저장된 자료는 키 없이 조회할 수 있습니다.")
        st.caption(f"키 파일 · {home / '.env'}")

    st.subheader("수집")
    market_col, button_col = st.columns(2, vertical_alignment="bottom")
    market = market_col.selectbox("시장", tuple(Market), key="toss-market")
    update_market = button_col.button(
        "보통주 목록 갱신",
        key="toss-master",
        disabled=credentials is None or is_running,
    )
    if update_market and credentials is not None:
        collector.start(credentials, market=market)
        st.rerun()

    master = collector.repository.preview(DataSet.MASTER, market.value, 5000)
    with st.form("toss-collection"):
        all_saved = st.checkbox("저장된 시장 목록 전체 사용", disabled=not master)
        symbols_raw = st.text_input(
            "종목코드",
            placeholder="예: 005930, 000660",
            key="toss-symbols",
        )
        today = datetime.now(KST).date()
        left, right = st.columns(2)
        start = left.date_input("시작일", today - timedelta(days=90), max_value=today)
        end = right.date_input("종료일", today - timedelta(days=1), max_value=today)
        capture_close = st.checkbox("오늘 마감 관측 · KST 20:30 이후")
        sets = st.multiselect(
            "수집 항목",
            SERIES,
            default=(DataSet.RAW_PRICE, DataSet.FLOW),
            format_func=LABELS.__getitem__,
        )
        refresh = st.checkbox("저장된 구간도 다시 조회")
        submitted = st.form_submit_button(
            "수집 시작",
            disabled=credentials is None or is_running,
            type="primary",
        )
    if submitted and credentials is not None:
        if start is None or end is None:
            st.error("시작일과 종료일을 입력하세요.")
        else:
            symbols = (
                tuple(str(row["key"]) for row in master)
                if all_saved
                else tuple(filter(None, re.split(r"[,\s]+", symbols_raw.strip())))
            )
            try:
                collector.start(
                    credentials,
                    request=CollectionRequest(symbols, tuple(sets), DateSpan(start, end), refresh),
                    capture_close=capture_close,
                )
            except DataError as error:
                st.error(str(error))
            else:
                st.rerun()

    @st.fragment(run_every=0.6 if is_running else None)
    def progress() -> None:
        state = collector.status()
        running = state.status is CollectionStatus.RUNNING
        if is_running and not running:
            st.rerun()
        if state.status is CollectionStatus.IDLE:
            return
        st.progress(
            state.done / max(state.total, 1),
            text=f"{state.status} · {state.done}/{state.total} · 저장 처리 {state.rows:,}행",
        )
        if running and st.button("수집 중지", key="toss-stop"):
            collector.stop()
            st.info("현재 요청이 끝나면 수집을 중지합니다.")
        if state.current:
            st.caption(state.current)
        if state.errors:
            with st.expander("응답 누락 및 오류", expanded=not running):
                for message in state.errors:
                    st.write(message)

    progress()
    st.divider()
    previews(collector.repository)


def previews(repository: ParquetRepository) -> None:
    st.subheader("저장된 데이터")
    dataset = st.selectbox("데이터 종류", tuple(DataSet), format_func=LABELS.__getitem__)
    keys = repository.keys(dataset)
    if not keys:
        st.info("선택한 종류의 저장 데이터가 없습니다.")
        return
    selected = st.selectbox("종목 또는 시장", keys, key=f"preview-{dataset.value}")
    try:
        rows = repository.preview(dataset, selected, 200)
    except (DataError, OSError) as error:
        st.error(f"저장 자료를 열 수 없습니다. {error}")
        return
    if not rows:
        st.info("표시할 기록이 없습니다.")
        return
    st.caption(f"최근 {len(rows):,}행 · {rows[-1]['session']}~{rows[0]['session']} · 출처 토스증권")
    if dataset in (DataSet.RAW_PRICE, DataSet.ADJUSTED_PRICE, DataSet.BENCHMARK):
        points: list[TableRow] = [
            {"날짜": str(row["session"]), "구분": LABELS[dataset], "값": float(str(row["close"]))}
            for row in rows
        ]
        unit = "pt" if dataset is DataSet.BENCHMARK else "원"
        line_chart(
            points, title=f"종가 ({unit})", colors={LABELS[dataset]: ACCENT}, axis_format=",.0f"
        )
        show_table(
            [
                {
                    "거래일": str(row["session"]),
                    "시가": str(row["open"]),
                    "고가": str(row["high"]),
                    "저가": str(row["low"]),
                    "종가": str(row["close"]),
                    "거래량(주)": str(row["volume"]),
                }
                for row in rows
            ]
        )
    elif dataset is DataSet.FLOW:
        show_table(
            [
                {
                    "관측일": str(row["session"]),
                    "개인(주)": quantity(row["individual_netBuyVolume"]),
                    "외국인(주)": quantity(row["foreigner_netBuyVolume"]),
                    "기관(주)": quantity(row["institution_netBuyVolume"]),
                    "기타법인(주)": quantity(row["otherCorporation_netBuyVolume"]),
                    "공급자 갱신 시각": str(row["available_at"]),
                }
                for row in rows
            ]
        )
    else:
        show_table(
            [
                {key: str(value) if value is not None else "—" for key, value in row.items()}
                for row in rows
            ]
        )


def quantity(value: object) -> str:
    return f"{value:,}" if isinstance(value, int) else "—"
