import sqlite3
from pathlib import Path
from time import monotonic
from typing import cast

import streamlit as st

from trading_system.application.live_broker import TossBroker
from trading_system.data.toss_http import TossClient, TossCredentials
from trading_system.data.toss_live import TossLiveAPI
from trading_system.data.toss_order_stream import OrderStream
from trading_system.data.types import KST, DataError
from trading_system.domain.live import LiveAccount, LiveError, LiveSnapshot
from trading_system.infrastructure.live_store import LiveStore
from trading_system.infrastructure.state import StateError
from trading_system.ui.components import show_table

ERRORS = (DataError, LiveError, StateError, OSError, ValueError, sqlite3.Error)


def live_screen(root: Path, home: Path) -> None:
    st.markdown(":gray-badge[LIVE] :blue-badge[조회 전용]")
    st.warning("실전 주문 비활성화 · 활성화와 금액·손실 한도는 별도 승인이 필요합니다.")
    st.button("자동매매 활성화", disabled=True, key="live-enable")
    try:
        store = LiveStore(root / "live/state.sqlite3")
        stopped = store.stopped()
        if st.button("비상 신규 주문 중지", disabled=stopped, key="live-stop"):
            store.stop()
            st.rerun()
        if stopped:
            st.info("이 앱의 비상 신규 주문 중지가 저장되었습니다.")
    except ERRORS as error:
        st.error(str(error))
        return

    credentials = TossCredentials.load(home)
    if credentials is None:
        st.info("토스증권 Open API 키를 설정하면 계좌와 주문 상태를 조회할 수 있습니다.")
        return
    credentials_key = "live-api-client"
    cached = cast(tuple[TossCredentials, TossClient] | None, st.session_state.get(credentials_key))
    if cached is None or cached[0] != credentials:
        close_stream()
        cached = (credentials, TossClient(credentials))
        st.session_state[credentials_key] = cached
        st.session_state.pop("live-accounts", None)
        st.session_state.pop("live-snapshot", None)
    client = cached[1]
    api = TossLiveAPI(client)
    if st.button("토스 계좌 조회", key="live-accounts-query"):
        close_stream()
        st.session_state.pop("live-snapshot", None)
        try:
            st.session_state["live-accounts"] = api.accounts()
        except ERRORS as error:
            st.session_state.pop("live-accounts", None)
            st.error(str(error))
    accounts = cast(tuple[LiveAccount, ...], st.session_state.get("live-accounts", ()))
    if not accounts:
        st.caption("계좌 조회 후 마스킹된 종합매매 계좌를 선택할 수 있습니다.")
        return
    by_fingerprint = {account.fingerprint: account for account in accounts}
    chosen = st.selectbox(
        "조회 계좌",
        list(by_fingerprint),
        key="live-account",
        format_func=lambda key: by_fingerprint[key].label,
    )
    if chosen is None:
        return
    account = by_fingerprint[chosen]
    stream = cast(tuple[str, OrderStream] | None, st.session_state.get("live-order-stream"))
    if stream is not None and stream[0] != chosen:
        close_stream()
    use_stream = st.checkbox("주문 이벤트 연결", key="live-stream-enabled")
    if not use_stream:
        close_stream()
    elif "live-order-stream" not in st.session_state:
        st.session_state["live-order-stream"] = (chosen, OrderStream(client, account.sequence))
        st.session_state["live-stream-revision"] = -1
    account_screen(TossBroker(api, store, account), use_stream)


def close_stream() -> None:
    stream = cast(tuple[str, OrderStream] | None, st.session_state.pop("live-order-stream", None))
    if stream is not None:
        stream[1].close()


def account_screen(broker: TossBroker, streaming: bool) -> None:
    account, store = broker.account, broker.store

    @st.fragment(run_every=2 if streaming else None)
    def details() -> None:
        refresh = st.button("주문·잔고 대조", key="live-refresh")
        changed = False
        if streaming:
            stream = cast(tuple[str, OrderStream], st.session_state["live-order-stream"])[1]
            state = stream.observe()
            st.caption(f"주문 이벤트 · {state.status}")
            changed = state.revision != st.session_state.get("live-stream-revision")
            if changed and monotonic() - st.session_state.get("live-last-sync", 0) < 5:
                changed = False
        if refresh or changed:
            try:
                snapshot = broker.snapshot()
            except ERRORS as error:
                st.warning(f"조회 실패 · {error}")
            else:
                st.session_state["live-snapshot"] = (account.fingerprint, snapshot)
                st.session_state["live-stream-revision"] = state.revision if streaming else -1
            finally:
                st.session_state["live-last-sync"] = monotonic()
        saved = cast(tuple[str, LiveSnapshot] | None, st.session_state.get("live-snapshot"))
        if saved is not None and saved[0] == account.fingerprint:
            show_snapshot(saved[1])
        st.subheader("앱 주문 전송 원장")
        entries = store.list(account.fingerprint)
        show_table(
            [
                {
                    "날짜": item.session.isoformat(),
                    "요청": item.action,
                    "전송 상태": item.status.value,
                    "확인 상태": item.observed_status or "—",
                    "체결 수량": item.observed_filled or "—",
                    "사유": item.message,
                }
                for item in entries
            ],
            empty="저장된 주문 전송 기록이 없습니다.",
        )

    details()


def show_snapshot(snapshot: LiveSnapshot) -> None:
    first, second = st.columns(2)
    first.metric("원화 매수 가능 금액", f"₩{snapshot.buying_power:,.0f}")
    second.metric("국내 보유 평가금액", f"₩{snapshot.holdings_value:,.0f}")
    st.caption(f"잔고·주문 조회 시각 {snapshot.checked_at.astimezone(KST):%Y-%m-%d %H:%M:%S} KST")
    st.subheader("국내 보유 종목")
    show_table(
        [
            {
                "종목": row.symbol,
                "종목명": row.name,
                "보유 수량": str(row.quantity),
                "평균 매수가": str(row.average),
                "현재가": str(row.last),
            }
            for row in snapshot.holdings
        ],
        empty="국내 보유 종목이 없습니다.",
    )
    st.subheader("국내 주문 상태")
    records = snapshot.orders_by_id()
    show_table(
        [
            {
                "종목": row.symbol,
                "방향": row.side,
                "상태": row.status,
                "주문량": str(row.quantity),
                "체결량": str(row.filled),
                "주문일시 (KST)": row.ordered_at.astimezone(KST).strftime("%Y-%m-%d %H:%M:%S"),
            }
            for row in sorted(records.values(), key=lambda item: item.ordered_at, reverse=True)
        ],
        empty="조회된 국내 주문이 없습니다.",
    )
