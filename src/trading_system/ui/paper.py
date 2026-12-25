import sqlite3
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import cast
from uuid import uuid4

import streamlit as st

from trading_system.application.paper_broker import OPEN, PaperBroker
from trading_system.data.toss_http import TossClient, TossCredentials
from trading_system.data.toss_paper import TossPaperFeed
from trading_system.data.types import KST, DataError, kr_symbol
from trading_system.domain.paper import (
    MAX_PRICE,
    MAX_QUANTITY,
    PaperError,
    PaperPolicy,
    PaperQuote,
    PaperSnapshot,
)
from trading_system.domain.trading import OrderRequest, OrderStatus, Side
from trading_system.infrastructure.state import StateError
from trading_system.ui.components import show_table

ERRORS = (PaperError, DataError, StateError, OSError, ValueError, sqlite3.Error)
LABELS = {
    OrderStatus.SUBMITTED: "대기",
    OrderStatus.PARTIAL: "부분 체결",
    OrderStatus.FILLED: "전량 체결",
    OrderStatus.CANCELED: "잔량 취소",
    OrderStatus.REJECTED: "거절",
}


@st.cache_resource(show_spinner=False)
def local_broker(path: Path, policy: PaperPolicy) -> PaperBroker:
    return PaperBroker(path, policy)


def kst(stamp: datetime) -> str:
    return stamp.astimezone(KST).strftime("%Y-%m-%d %H:%M:%S")


def paper_screen(root: Path, home: Path, policy: PaperPolicy) -> None:
    st.markdown(":blue-badge[가상 계좌] :gray-badge[PAPER]")
    source = st.radio(
        "시세 출처",
        ("로컬 연습", "토스증권 실시간 호가"),
        horizontal=True,
        key="paper-source",
    )
    live = source == "토스증권 실시간 호가"
    account_type = "toss" if live else "practice"
    path = root / "paper" / ("state.sqlite3" if live else "practice.sqlite3")
    try:
        broker = local_broker(path, policy)
    except ERRORS as error:
        st.error(f"모의 계좌를 열지 못했습니다. {error}")
        return
    raw_symbol = st.text_input(
        "종목 코드", "005930", max_chars=6, key=f"paper-symbol-{account_type}"
    )
    try:
        symbol = kr_symbol(raw_symbol)
    except DataError as error:
        st.error(str(error))
        symbol = None

    credentials = TossCredentials.load(home) if live else None
    auto = False
    feed = None
    if live:
        if credentials is None:
            st.info("저장된 토스증권 Open API 키를 확인하세요.")
        else:
            cached = cast(
                tuple[TossCredentials, TossPaperFeed] | None, st.session_state.get("paper-feed")
            )
            if cached is None or cached[0] != credentials:
                cached = (credentials, TossPaperFeed(TossClient(credentials)))
                st.session_state["paper-feed"] = cached
            feed = cached[1]
            auto = st.checkbox(
                "선택 종목 호가 5초마다 갱신", key="paper-auto", disabled=symbol is None
            )
        st.caption("선택한 종목의 토스증권 호가를 읽어 가상 계좌에서 체결을 계산합니다.")
    else:
        st.caption("연습에서 입력한 가격과 잔량으로 체결을 재현합니다.")

    @st.fragment(run_every=5 if auto else None)
    def controls() -> None:
        metrics = st.container()
        try:
            if live:
                refresh = st.button(
                    "토스증권 호가 조회",
                    key="paper-refresh",
                    disabled=feed is None or symbol is None,
                )
                if (refresh or auto) and feed is not None and symbol is not None:
                    try:
                        updated = broker.apply_quote(feed.quote(symbol))
                    except ERRORS as error:
                        st.warning(f"시세 조회 실패 · {error}")
                    else:
                        if refresh:
                            st.caption(
                                "호가 저장 완료" if updated else "저장된 호가와 같은 시각입니다."
                            )
            elif symbol is not None:
                practice_quote(broker, symbol)
            snapshot = broker.snapshot()
            quote = snapshot.quotes.get(symbol) if symbol is not None else None
            if quote is not None:
                age = (broker.now() - quote.observed_at).total_seconds()
                buy = f"₩{quote.bid:,} · {quote.bid_size:,}주" if quote.bid else "—"
                sell = f"₩{quote.ask:,} · {quote.ask_size:,}주" if quote.ask else "—"
                st.caption(
                    f"{quote.symbol} · {kst(quote.observed_at)} KST · "
                    f"매수 호가 {buy} · 매도 호가 {sell}"
                )
                if age > policy.quote_max_age_seconds:
                    st.warning("호가 유효 시간이 지났습니다. 최신 호가에서 체결할 수 있습니다.")
            if symbol is not None:
                order_form(broker, symbol, account_type)
            # Reread after order submission or a quote-triggered fill.
            snapshot = broker.snapshot()
            action, check = st.columns(2)
            halt_label = "신규 매수 재개" if snapshot.halted else "신규 매수 중지"
            if action.button(halt_label, key="paper-halt"):
                broker.set_halted(not snapshot.halted)
                snapshot = broker.snapshot()
            if check.button("원장 대조", key="paper-reconcile"):
                fills, positions = broker.reconcile()
                st.success(f"저장 복구 확인 · 체결 {fills}건 · 보유 {positions}종목 · 잔고 일치")
            snapshot = order_history(broker, snapshot, account_type)
            with metrics:
                show_account(snapshot)
            fill_history(snapshot)
        except ERRORS as error:
            st.error(str(error))

    controls()


def practice_quote(broker: PaperBroker, symbol: str) -> None:
    with st.form("paper-practice-quote"):
        left, center, right = st.columns(3)
        bid = left.number_input("연습 매수 호가 (원)", 1, MAX_PRICE, 72_500, key="paper-bid")
        ask = center.number_input("연습 매도 호가 (원)", 1, MAX_PRICE, 72_500, key="paper-ask")
        size = right.number_input("양쪽 연습 잔량 (주)", 1, MAX_QUANTITY, 100, key="paper-size")
        if st.form_submit_button("가상 호가 적용", key="paper-practice-apply"):
            broker.apply_quote(PaperQuote(symbol, broker.now(), bid, ask, size, size))
            st.success("가상 호가 저장 완료")


def order_form(broker: PaperBroker, symbol: str, account_type: str) -> None:
    st.subheader("가상 주문")
    kind = st.radio(
        "주문 방식", ("시장가", "지정가"), horizontal=True, key=f"paper-kind-{account_type}"
    )
    with st.form(f"paper-order-{account_type}"):
        a, b, c = st.columns(3)
        side = a.selectbox(
            "매수·매도",
            (Side.BUY, Side.SELL),
            format_func=lambda value: "매수" if value is Side.BUY else "매도",
            key=f"paper-side-{account_type}",
        )
        amount = b.number_input(
            "수량 (주)", 1, MAX_QUANTITY, 1, key=f"paper-quantity-{account_type}"
        )
        limit = c.number_input(
            "지정가 (원)",
            1,
            MAX_PRICE,
            72_500,
            disabled=kind != "지정가",
            key=f"paper-limit-{account_type}",
        )
        submitted = st.form_submit_button("가상 주문 전송", key="paper-submit", type="primary")
    if submitted and side is not None:
        request_key = f"paper-request-{account_type}"
        if request_key not in st.session_state:
            st.session_state[request_key] = uuid4().hex
        request = OrderRequest(
            st.session_state[request_key],
            symbol,
            side,
            amount,
            broker.now().astimezone(KST).date(),
            Decimal(limit) if kind == "지정가" else None,
        )
        result = broker.submit(request)
        st.session_state.pop(request_key, None)
        if result.status is OrderStatus.REJECTED:
            record = next(
                row
                for row in broker.snapshot().orders
                if row.record.request.client_order_id == request.client_order_id
            )
            st.warning(f"가상 주문 거절 · {record.message}")
        else:
            st.success(
                f"주문과 잔고 저장 완료 · {LABELS[result.status]} · {result.filled_quantity}주"
            )


def show_account(snapshot: PaperSnapshot) -> None:
    a, b, c, d = st.columns(4)
    a.metric("가상 순자산", f"₩{snapshot.account.equity:,.0f}")
    b.metric("가용 현금", f"₩{snapshot.account.available_cash:,.0f}")
    c.metric("매수 예약금", f"₩{snapshot.reserved_cash:,}")
    d.metric("누적 실현손익", f"₩{snapshot.realized:,}")
    st.subheader("가상 보유 잔고")
    show_table(
        [
            {
                "종목": position.symbol,
                "보유 수량": position.quantity,
                "매도 가능": snapshot.free_shares[position.symbol],
                "평균 원가": f"₩{position.average_cost:,.2f}",
                "최초 보유일": position.opened_session.isoformat(),
            }
            for position in snapshot.account.positions
        ],
        empty="가상 보유 종목이 없습니다.",
    )


def order_history(broker: PaperBroker, snapshot: PaperSnapshot, account_type: str) -> PaperSnapshot:
    st.subheader("모의 주문 내역")
    opened = {
        item.record.request.client_order_id: item
        for item in snapshot.orders
        if item.record.status in OPEN
    }
    if opened:
        select, button = st.columns([2, 1])
        selected = select.selectbox(
            "취소할 미체결 주문",
            list(opened),
            key=f"paper-cancel-id-{account_type}",
            format_func=lambda key: f"{opened[key].record.request.symbol} · {key[:8]}",
        )
        cancel = button.button("미체결 잔량 취소", key="paper-cancel", disabled=selected is None)
        if cancel and selected is not None:
            broker.cancel(selected)
            st.success("잔여 주문 취소 완료")
            snapshot = broker.snapshot()
    show_table(
        [
            {
                "주문 ID": item.record.request.client_order_id,
                "주문 시각 (KST)": kst(item.created_at),
                "종목": item.record.request.symbol,
                "구분": item.record.request.side.value,
                "지정가": f"{item.record.request.limit_price:,}"
                if item.record.request.limit_price
                else "시장가",
                "주문": item.record.request.quantity,
                "체결": item.record.filled_quantity,
                "상태": LABELS[item.record.status],
                "사유": item.message,
            }
            for item in snapshot.orders
        ],
        empty="저장된 가상 주문이 없습니다.",
    )
    return snapshot


def fill_history(snapshot: PaperSnapshot) -> None:
    st.subheader("가상 체결 내역")
    show_table(
        [
            {
                "주문 ID": fill.order_id,
                "체결 시각 (KST)": kst(fill.filled_at),
                "호가 시각 (KST)": kst(fill.quote_at),
                "종목": fill.symbol,
                "구분": fill.side.value,
                "수량": fill.quantity,
                "체결가 (원)": fill.price,
                "수수료 (원)": fill.fee,
                "매도세 (원)": fill.tax,
                "실현손익 (원)": fill.realized,
            }
            for fill in snapshot.fills
        ],
        empty="저장된 가상 체결이 없습니다.",
    )
