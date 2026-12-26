from datetime import datetime
from os import environ
from pathlib import Path

import streamlit as st

from trading_system.application.monthly_universe import previous_month
from trading_system.application.universe_refresh import UniverseRefresh
from trading_system.data.krx_universe import load_krx_key
from trading_system.data.public_data_http import KEY_NAME, load_public_data_key
from trading_system.data.types import KST, DataError
from trading_system.data.universe_files import UniverseStore
from trading_system.domain.market import Market
from trading_system.domain.universe import UniversePolicy, UniverseSnapshot
from trading_system.ui.components import TableRow, show_table


@st.cache_resource
def refresh_service(root: Path, policy: UniversePolicy) -> UniverseRefresh:
    return UniverseRefresh(UniverseStore(root), policy)


def universe_screen(config_path: Path, data_root: Path, policy: UniversePolicy) -> None:
    root = Path(environ.get("STOCK_TRADING_DATA_ROOT", str(data_root))) / "universe"
    home = Path(environ.get("STOCK_TRADING_HOME", str(config_path.resolve().parent.parent)))
    service = refresh_service(root, policy)
    st.markdown(":green-badge[월별 유니버스]")
    st.caption(
        f"최근 {policy.window}거래일 거래대금 중앙값"
        f" · 상장 {policy.minimum_listing_sessions}거래일 이상"
    )
    with st.expander("월별 유니버스 생성", expanded=not service.store.months()):
        generate(service, home)
    try:
        display_snapshot(service.store)
    except DataError as error:
        st.error(str(error))


def generate(service: UniverseRefresh, home: Path) -> None:
    today = datetime.now(KST).date()
    month = st.date_input("적용월", value=today.replace(day=1), max_value=today)
    if month is None:
        return
    month = month.replace(day=1)
    status = service.status()
    public_tab, zip_tab, api_tab = st.tabs(("공공데이터포털", "자료 ZIP", "기존 KRX Open API"))
    with public_tab:
        portal_key = load_public_data_key(home)
        if not portal_key:
            st.info(f"프로젝트 .env에 공공데이터포털 인증키 {KEY_NAME}을 설정하세요.")
        st.markdown(
            "[주식시세정보](https://www.data.go.kr/data/15094808/openapi.do) · "
            "[KRX상장종목정보](https://www.data.go.kr/data/15094775/openapi.do) · "
            "[주식발행정보](https://www.data.go.kr/data/15043423/openapi.do)"
        )
        portal_status = st.file_uploader(
            "선정 기준일 거래 상태 CSV",
            type="csv",
            key="universe-public-status-csv",
            help="기준일 상태를 확인하지 못한 순위 대상이 있으면 예비 결과로 저장합니다.",
        )
        if st.button(
            "공공데이터포털에서 수집하고 생성",
            key="universe-public",
            disabled=not portal_key or status.running,
        ):
            service.start(
                month,
                portal_key,
                portal_status.getvalue() if portal_status is not None else None,
                public=True,
            )
            st.rerun()
    with api_tab:
        key = load_krx_key(home)
        if not key:
            st.info("KRX Open API 신규 키 발급이 중단되었습니다. 자료 ZIP을 가져올 수 있습니다.")
        risk = st.file_uploader(
            "선정 기준일의 위험 상태 CSV",
            type="csv",
            key="universe-risk-csv",
            help="관리종목, 거래정지, 정리매매 등을 포함한 기준일별 상태입니다.",
        )
        if st.button(
            "KRX에서 수집하고 생성", key="universe-krx", disabled=not key or status.running
        ):
            service.start(month, key, risk.getvalue() if risk is not None else None)
            st.rerun()
    with zip_tab:
        st.caption("ZIP에는 sessions.csv, listings.csv, turnover.csv가 필요합니다.")
        archive = st.file_uploader("KRX 거래일·종목·거래대금 ZIP", type="zip", key="universe-zip")
        if st.button(
            "ZIP에서 생성", key="universe-import", disabled=archive is None or status.running
        ):
            assert archive is not None
            try:
                snapshot = service.import_bundle(month, archive.getvalue())
            except (DataError, OSError) as error:
                st.error(str(error))
            else:
                label = "예비 결과" if snapshot.preliminary else "월별 결과"
                st.success(f"{month:%Y-%m} {label} 저장 완료")

    @st.fragment(run_every=0.8 if status.running else None)
    def progress() -> None:
        current = service.status()
        if status.running and not current.running:
            st.rerun()
        if current.running:
            st.progress(current.completed / current.required, text=current.message)
            if st.button("수집 중지", key="universe-cancel"):
                service.stop()
        elif current.error:
            st.error(current.message)
        elif current.message:
            st.success(current.message)

    progress()


def display_snapshot(store: UniverseStore) -> None:
    months = store.months()
    if not months:
        st.info("저장된 월별 결과가 없습니다. 공공데이터포털이나 자료 ZIP으로 생성하세요.")
        return
    st.subheader("저장된 월별 결과")
    month_col, market_col, filter_col = st.columns(3)
    month = month_col.selectbox("월", months, format_func=lambda value: f"{value:%Y-%m}")
    market = market_col.selectbox("시장", ("전체", *(item.value for item in Market)))
    selection = filter_col.selectbox("보기", ("전체", "편입", "제외", "전월 대비 변경"))
    verified = store.load(month)
    preview = store.load(month, preliminary=True)
    selected = verified or preview
    if verified is not None and preview is not None and st.checkbox("같은 달의 예비 결과 보기"):
        selected = preview
    if selected is None:
        return
    if selected.preliminary:
        st.warning("예비 결과 · 기준일 종목 정보 또는 거래 상태가 일부 확인되지 않았습니다.")
    st.caption(
        f"기준일 {selected.cutoff} · 거래대금 관측 {selected.window_start}~{selected.cutoff}"
        f" · 출처 {selected.source}"
    )

    for column, item in zip(st.columns(2), Market, strict=True):
        count = sum(row.market is item and row.included for row in selected.rows)
        column.metric(f"{item.value} 편입", f"{count} / {selected.policy.limit(item)}")

    prior = store.load(previous_month(month), preliminary=selected.preliminary)
    query = (
        st.text_input("종목 검색", placeholder="종목명 또는 코드", key="universe-search")
        .strip()
        .lower()
    )
    rows = comparison_rows(selected, prior)
    filtered = [
        row
        for row in rows
        if (market == "전체" or row["시장"] == market)
        and (not query or query in f"{row['종목코드']} {row['종목명']}".lower())
        and (
            selection == "전체"
            or selection == row["결과"]
            or (selection == "전월 대비 변경" and row["전월 대비"] in ("신규 편입", "편출"))
        )
    ]
    show_table(filtered, empty="조건에 맞는 종목이 없습니다.")


def comparison_rows(
    current: UniverseSnapshot,
    prior: UniverseSnapshot | None,
) -> list[TableRow]:
    previous = (
        {(row.market, row.symbol): row for row in prior.rows if row.included} if prior else {}
    )
    seen = set()
    items: list[TableRow] = []
    for row in current.rows:
        key = row.market, row.symbol
        seen.add(key)
        change = "—"
        if prior is not None:
            if row.included:
                change = "유지" if key in previous else "신규 편입"
            elif key in previous:
                change = "편출"
        median = "—"
        if row.twice_median_won is not None:
            median = f"{row.twice_median_won // 2:,}" + (".5" if row.twice_median_won % 2 else "")
        items.append(
            {
                "시장": row.market.value,
                "종목코드": row.symbol,
                "종목명": row.name,
                "순위": str(row.rank) if row.rank is not None else "—",
                "거래대금 중앙값(원)": median,
                "상장 거래일(확인분)": str(row.listing_sessions)
                if row.listing_sessions is not None
                else "—",
                "결과": "편입" if row.included else "제외",
                "전월 대비": change,
                "사유": row.reason.value,
                "거래 상태": row.status.value,
            }
        )
    for key, row in previous.items():
        if key not in seen:
            items.append(
                {
                    "시장": row.market.value,
                    "종목코드": row.symbol,
                    "종목명": row.name,
                    "순위": "—",
                    "거래대금 중앙값(원)": "—",
                    "상장 거래일(확인분)": "—",
                    "결과": "제외",
                    "전월 대비": "편출",
                    "사유": "기준일 종목 목록에서 제외",
                    "거래 상태": "—",
                }
            )
    return items
