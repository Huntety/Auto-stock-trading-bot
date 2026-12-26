from datetime import date, datetime, timedelta
from pathlib import Path

import altair as alt
import streamlit as st

from trading_system.data.model_store import read_json, research_bundles
from trading_system.data.public_data_http import PublicDataset, Rows
from trading_system.data.public_universe import CACHE, cached_rows, field, market_of, symbol
from trading_system.data.repository import ParquetRepository
from trading_system.data.toss_http import TossClient, TossCredentials
from trading_system.data.toss_paper import TossPaperFeed
from trading_system.data.types import KST, DataError, DataRow, DataSet
from trading_system.data.universe_files import UniverseStore
from trading_system.domain.market import Market
from trading_system.domain.paper import PaperQuote
from trading_system.domain.universe import UniverseSnapshot
from trading_system.ui.components import KOSDAQ_COLOR, KOSPI_COLOR, TableRow, line_chart, show_table

TOSS = "토스증권"
PORTAL = "공공데이터포털"
UP = "#FF756D"
DOWN = "#59A9F3"
INDEX_COLORS = {Market.KOSPI.value: KOSPI_COLOR, Market.KOSDAQ.value: KOSDAQ_COLOR}
type PriceFile = tuple[Path, int]


def latest_universe(root: Path) -> UniverseSnapshot | None:
    store = UniverseStore(root / "universe")
    months = store.months()
    return (store.load(months[0]) or store.load(months[0], preliminary=True)) if months else None


def joined_series(
    stores: tuple[ParquetRepository, ...], dataset: DataSet, key: str, limit: int
) -> list[DataRow]:
    rows: dict[date, DataRow] = {}
    for repo in stores:
        for row in repo.preview(dataset, key, limit):
            session, observed = row["session"], row["collected_at"]
            if type(session) is not date or not isinstance(observed, datetime):
                continue
            existing = rows.get(session)
            if existing is None or (
                isinstance(prev := existing["collected_at"], datetime) and observed > prev
            ):
                rows[session] = row
    return [rows[session] for session in sorted(rows)[-limit:]]


def portal_files(root: Path) -> list[PriceFile]:
    path = root / "universe" / CACHE / PublicDataset.PRICES.name.lower()
    files = sorted(path.glob("????-??-??.json"))[-60:]
    return [(item, item.stat().st_mtime_ns) for item in files]


@st.cache_data(show_spinner=False, max_entries=8)
def portal_day(file: PriceFile) -> Rows:
    path, _modified = file
    return cached_rows(path, date.fromisoformat(path.stem), PublicDataset.PRICES)


def portal_number(row: dict[str, object], key: str) -> int | None:
    amount = field(row, key).replace(",", "")
    return int(amount) if amount.isascii() and amount.isdecimal() else None


@st.cache_data(show_spinner=False, max_entries=40)
def portal_series(files: tuple[PriceFile, ...], code: str, market: Market) -> list[DataRow]:
    result: list[DataRow] = []
    for path, _modified in files:
        day = date.fromisoformat(path.stem)
        rows = cached_rows(path, day, PublicDataset.PRICES)
        for row in rows:
            if market_of(row) is not market or symbol(row) != code:
                continue
            result.append(
                {
                    "session": day,
                    "open": portal_number(row, "mkp"),
                    "high": portal_number(row, "hipr"),
                    "low": portal_number(row, "lopr"),
                    "close": portal_number(row, "clpr"),
                    "volume": portal_number(row, "trqu"),
                }
            )
            break
    return result


def points(rows: list[DataRow]) -> list[TableRow]:
    result: list[TableRow] = []
    for row in rows:
        fields = {key: row[key] for key in ("open", "high", "low", "close", "volume")}
        if any(value is None for value in fields.values()) or not isinstance(row["session"], date):
            continue
        values = {key: float(str(value)) for key, value in fields.items()}
        if (
            not 0 < values["low"] <= min(values["open"], values["close"])
            or values["high"] < max(values["open"], values["close"])
            or values["volume"] < 0
        ):
            continue
        result.append({"날짜": row["session"].isoformat(), **values})
    return result


def candle_chart(rows: list[TableRow]) -> None:
    interval = max(1, (len(rows) + 3) // 5)
    ticks = [str(row["날짜"]) for row in rows[:-1:interval]] + [str(rows[-1]["날짜"])]
    chart = alt.Chart({"values": rows}).encode(
        x=alt.X(
            "날짜:O",
            sort="ascending",
            title=None,
            axis=alt.Axis(values=ticks, labelExpr="slice(datum.label, 5)", labelAngle=0),
        ),
        color=alt.condition("datum.close >= datum.open", alt.value(UP), alt.value(DOWN)),
        tooltip=[
            alt.Tooltip("날짜:O", title="거래일"),
            *[
                alt.Tooltip(f"{key}:Q", title=label, format=",.0f")
                for key, label in (
                    ("open", "시가"),
                    ("high", "고가"),
                    ("low", "저가"),
                    ("close", "종가"),
                    ("volume", "거래량"),
                )
            ],
        ],
    )
    scale = alt.Scale(zero=False)
    ranges = chart.mark_rule().encode(
        y=alt.Y("low:Q", title="원", scale=scale, axis=alt.Axis(format=",.0f")),
        y2="high:Q",
    )
    bodies = chart.mark_bar(size=8).encode(y=alt.Y("open:Q", title="원", scale=scale), y2="close:Q")
    st.altair_chart((ranges + bodies).properties(height=275), width="stretch")


def quote_card(symbol_code: str, home: Path) -> None:
    credentials = TossCredentials.load(home)
    enabled = credentials is not None
    if st.button("토스증권 호가 조회", key="overview-quote", disabled=not enabled) and credentials:
        try:
            st.session_state["overview-orderbook"] = TossPaperFeed(TossClient(credentials)).quote(
                symbol_code
            )
        except (DataError, OSError, ValueError) as error:
            st.session_state.pop("overview-orderbook", None)
            st.warning(f"호가 조회 실패 · {error}")
    quote = st.session_state.get("overview-orderbook")
    if not isinstance(quote, PaperQuote) or quote.symbol != symbol_code:
        return
    age = datetime.now(KST) - quote.observed_at
    stale = "" if timedelta(0) <= age <= timedelta(seconds=60) else " · 최신 호가 아님"
    st.caption(f"토스증권 · {quote.observed_at.astimezone(KST):%m-%d %H:%M:%S} KST{stale}")
    bid, ask = st.columns(2)
    bid.metric("최우선 매수", f"{quote.bid:,}원" if quote.bid is not None else "—")
    ask.metric("최우선 매도", f"{quote.ask:,}원" if quote.ask is not None else "—")


def close_caption(rows: list[TableRow]) -> None:
    if not rows:
        st.info("선택한 종목과 출처에 저장된 일봉이 없습니다.")
        return
    latest = float(rows[-1]["close"])
    variation = ""
    if len(rows) > 1 and (previous := float(rows[-2]["close"])) > 0:
        variation = f" · 직전 표시 종가 대비 {latest / previous - 1:+.2%}"
    st.caption(f"{rows[-1]['날짜']} 종가 · {latest:,.0f}원{variation}")
    candle_chart(rows)


def market_summary(
    indexes: dict[Market, list[DataRow]], snapshot: UniverseSnapshot | None, n: int
) -> None:
    cells = st.columns(4)
    for cell, market in zip(cells[:2], Market, strict=True):
        rows = points(indexes[market])
        latest = float(rows[-1]["close"]) if rows else None
        delta = None
        if len(rows) > 1 and latest is not None and (previous := float(rows[-2]["close"])) > 0:
            delta = f"{latest / previous - 1:+.2%}"
        cell.metric(market.value, f"{latest:,.2f}" if latest is not None else "—", delta)
        if rows:
            cell.caption(f"{rows[-1]['날짜']} 종가 · 토스증권")
    total = sum(row.included for row in snapshot.rows) if snapshot is not None else None
    cells[2].metric("월별 유니버스", f"{total}종목" if total is not None else "—")
    if snapshot is not None:
        state = "예비" if snapshot.preliminary else "검증"
        cells[2].caption(f"{snapshot.month:%Y-%m} · {state} · 기준일 {snapshot.cutoff}")
    cells[3].metric("정식 학습 자료", f"{n}개")


def index_chart(indexes: dict[Market, list[DataRow]], limit: int) -> None:
    closes = {
        market: {row["날짜"]: float(row["close"]) for row in points(rows)}
        for market, rows in indexes.items()
    }
    dates = sorted(closes[Market.KOSPI].keys() & closes[Market.KOSDAQ].keys())[-limit:]
    if len(dates) < 2:
        st.info("비교할 두 시장의 공통 거래일이 부족합니다.")
        return
    rows = [
        {"날짜": day, "구분": market.value, "값": prices[day] / prices[dates[0]] - 1}
        for market, prices in closes.items()
        if prices[dates[0]] > 0
        for day in dates
    ]
    line_chart(rows, title="기간 수익률", colors=INDEX_COLORS, height=205)
    st.caption(f"{dates[0]}~{dates[-1]} · 첫 거래일 종가 기준")


def turnover_table(files: list[PriceFile], members: dict[str, tuple[str, Market]]) -> None:
    if not files or not members:
        st.info("편입 종목의 거래대금 자료가 없습니다.")
        return
    latest = files[-1]
    amounts = []
    for row in portal_day(latest):
        code = symbol(row)
        member = members.get(code)
        value = portal_number(row, "trPrc")
        if member is not None and member[1] is market_of(row) and value is not None:
            amounts.append((value, member[0], code))
    if amounts:
        st.caption(f"{latest[0].stem} · 공공데이터포털")
    view: list[TableRow] = [
        {"종목": name, "코드": code, "거래대금(원)": value}
        for value, name, code in sorted(amounts, reverse=True)[:5]
    ]
    show_table(view, empty="편입 종목의 거래대금 자료가 없습니다.")


def operation_panel(root: Path) -> None:
    reports = root / "operations"
    outcomes = {
        "captured": "수집 완료",
        "partial-capture": "일부 수집",
        "deadline": "수집 마감",
        "today-benchmark-unavailable": "당일 지수 미입수",
        "scheduled-market-closed": "휴장",
        "outside-capture-window": "수집 시간 아님",
        "universe-unavailable": "유니버스 대기",
        "waiting-for-capture": "관측 대기",
        "waiting-for-verified-universe": "검증 유니버스 대기",
        "waiting-for-mature-labels": "청산 라벨 대기",
        "waiting-for-benchmark-coverage": "지수 관측 대기",
        "training-unchanged": "기존 묶음 사용 중",
        "training-published": "학습 묶음 저장",
    }
    for title, filename in (
        ("마감 수집", "capture-close-latest.json"),
        ("학습 데이터", "prepare-close-training-latest.json"),
    ):
        path = reports / filename
        if not path.is_file():
            st.write(f"{title} · 실행 기록 없음")
            continue
        try:
            data = read_json(path)
        except DataError:
            st.write(f"{title} · 실행 기록을 읽을 수 없습니다.")
            continue
        outcome = str(data.get("outcome", ""))
        timestamp = f"{data['session']} · " if data.get("session") else ""
        description = outcomes.get(outcome, "오류" if data.get("error") else "확인 필요")
        st.write(f"**{title}** · {timestamp}{description}")
        if isinstance(coverage := data.get("coverage"), dict):
            st.caption(
                f"원주가 {coverage.get('candles', 0)}/{data.get('symbols', 0)} · "
                f"수급 {coverage.get('investor-flow', 0)}/{data.get('symbols', 0)}"
            )


def stock_panel(
    stores: tuple[ParquetRepository, ...],
    files: list[PriceFile],
    members: dict[str, tuple[str, Market]],
    home: Path,
) -> None:
    toss_symbols = {code for repo in stores for code in repo.keys(DataSet.RAW_PRICE)}
    names = {code: item[0] for code, item in members.items()} if files else {}
    for code in sorted(toss_symbols):
        if code in names:
            continue
        details = stores[0].preview(DataSet.DETAILS, code, 1)
        names[code] = str(details[0]["name"]) if details else code
    if not names:
        st.info("종목 일봉을 수집하면 여기에 표시됩니다.")
        return
    codes = sorted(names)
    symbol_col, source_col, period_col = st.columns([2, 1.3, 1])
    code = symbol_col.selectbox(
        "종목",
        codes,
        index=codes.index("005930") if "005930" in names else 0,
        format_func=lambda value: f"{names[value]} ({value})",
        key="overview-stock",
    )
    sources = ([TOSS] if code in toss_symbols else []) + (
        [PORTAL] if files and code in members else []
    )
    source = source_col.selectbox("출처", sources, key=f"overview-source-{code}")
    limit = period_col.selectbox(
        "기간", (20, 60), format_func=lambda value: f"{value}거래일", key="overview-window"
    )
    if source == PORTAL:
        bars = portal_series(tuple(files[-limit:]), code, members[code][1])
    else:
        bars = joined_series(stores, DataSet.RAW_PRICE, code, limit)
    close_caption(points(bars))
    quote_card(code, home)


def overview_screen(root: Path, home: Path) -> None:
    st.markdown(":green-badge[실제 시장 데이터]")
    try:
        stores = (ParquetRepository(root / "toss"), ParquetRepository(root / "close-capture"))
        snapshot = latest_universe(root)
        members = (
            {row.symbol: (row.name, row.market) for row in snapshot.rows if row.included}
            if snapshot is not None
            else {}
        )
        indexes = {
            market: joined_series(stores, DataSet.BENCHMARK, market.value, 60) for market in Market
        }
        files = portal_files(root)
        market_summary(indexes, snapshot, len(research_bundles(root, training_only=True)))
        main, side = st.columns([2.1, 1], gap="medium")
        with main, st.container(border=True):
            st.subheader("종목 시세")
            stock_panel(stores, files, members, home)
        with side, st.container(border=True):
            st.subheader("시장 지수 수익률")
            index_chart(indexes, 20)
        rankings, operations = st.columns([1.2, 1], gap="medium")
        with rankings, st.container(border=True):
            st.subheader("유니버스 거래대금")
            turnover_table(files, members)
        with operations, st.container(border=True):
            st.subheader("자동 수집")
            operation_panel(root)
    except (DataError, OSError, ValueError) as error:
        st.error(f"현재 시장 자료를 표시하지 못했습니다. {error}")
