import re
from collections.abc import Callable
from datetime import UTC, date, datetime

from trading_system.application.backtest_risk import tick
from trading_system.data.toss_http import TossHttpError
from trading_system.data.toss_live import TossLiveAPI
from trading_system.data.types import KST, DataError, kr_symbol
from trading_system.domain.live import (
    Dispatch,
    DispatchStatus,
    LiveAccount,
    LiveApproval,
    LiveError,
    LiveSnapshot,
)
from trading_system.domain.trading import OrderRequest, Side
from trading_system.infrastructure.live_store import LiveStore


class TossBroker:
    """Guarded write path. The desktop read-only session supplies no approval."""

    def __init__(
        self,
        api: TossLiveAPI,
        store: LiveStore,
        account: LiveAccount,
        *,
        approval: LiveApproval | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.api = api
        self.store = store
        self.account = account
        self.approval = approval
        self.clock = clock

    def snapshot(self) -> LiveSnapshot:
        snapshot = self.api.snapshot(self.account)
        self.store.reconcile(self.account.fingerprint, snapshot)
        return snapshot

    def _approval(self) -> tuple[LiveApproval, date]:
        session = self.clock().astimezone(KST).date()
        approval = self.approval
        if (
            approval is None
            or approval.session != session
            or (approval.account_fingerprint != self.account.fingerprint)
        ):
            raise LiveError("실전 주문에는 해당 계좌와 날짜에 대한 별도 승인이 필요합니다.")
        if self.account not in self.api.accounts():
            raise LiveError("승인 계좌의 연결 정보를 다시 확인하세요.")
        return approval, session

    def submit(self, request: OrderRequest) -> Dispatch:
        approval, session = self._approval()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,36}", request.client_order_id):
            raise LiveError("토스증권 주문 ID 형식을 확인하세요.")
        if kr_symbol(request.symbol) != request.symbol or request.signal_session != session:
            raise LiveError("종목 코드와 오늘의 주문 거래일을 확인하세요.")
        price = request.limit_price
        if price is None or price != price.to_integral_value() or price % tick(price):
            raise LiveError("원 단위 지정가와 호가 단위를 확인하세요.")
        notional = int(price) * request.quantity
        if notional > approval.max_order or notional >= 100_000_000:
            raise LiveError("승인된 주문 금액 한도를 초과합니다.")
        key = request.client_order_id
        payload = {
            "symbol": request.symbol,
            "side": request.side.value,
            "quantity": request.quantity,
            "price": int(price),
            "session": session.isoformat(),
        }
        old = self.store.lookup(self.account.fingerprint, key, payload)
        if old is not None:
            return old
        self.api.require_common_share(request.symbol)
        if request.side is Side.BUY:
            power = self.api.buying_power(self.account)
            holdings, _ = self.api.holdings(self.account)
            if power < notional:
                raise LiveError("증권사의 원화 매수 가능 금액이 부족합니다.")
            if approval.opening_mark - (power + holdings) >= approval.max_loss:
                raise LiveError("승인된 손실 한도에 도달했습니다.")
        elif self.api.sellable(self.account, request.symbol) < request.quantity:
            raise LiveError("증권사의 매도 가능 수량이 부족합니다.")
        old = self.store.begin(
            self.account.fingerprint,
            key,
            "SUBMIT",
            payload,
            session=session,
            buy_won=notional if request.side is Side.BUY else 0,
            max_day_buy=approval.max_day_buy,
        )
        return old or self._dispatch(key, lambda: self.api.submit(self.account, request))

    def cancel(self, broker_id: str) -> Dispatch:
        _, session = self._approval()
        key = f"cancel:{broker_id}"
        payload = {"broker_id": broker_id}
        old = self.store.lookup(self.account.fingerprint, key, payload)
        if old is not None:
            return old
        own = self.api.order(self.account, broker_id)
        if own.status not in {"PENDING", "PARTIAL_FILLED"} or own.filled >= own.quantity:
            raise LiveError("현재 증권사 상태에서 취소할 수 없습니다.")
        old = self.store.begin(self.account.fingerprint, key, "CANCEL", payload, session=session)
        return old or self._dispatch(key, lambda: self.api.cancel(self.account, broker_id))

    def _dispatch(self, key: str, send: Callable[[], str]) -> Dispatch:
        identity = self.account.fingerprint
        try:
            broker_id = send()
        except TossHttpError as error:
            if error.status in {400, 401, 403, 422, 429}:
                return self.store.finish(
                    identity,
                    key,
                    DispatchStatus.REJECTED,
                    None,
                    f"증권사 요청 거절 (HTTP {error.status})",
                )
        except (DataError, OSError):
            pass
        else:
            return self.store.finish(
                identity,
                key,
                DispatchStatus.ACKNOWLEDGED,
                broker_id,
                "접수 응답 수신 · 체결 여부는 증권사 상태로 확인",
            )
        return self.store.finish(
            identity,
            key,
            DispatchStatus.UNKNOWN,
            None,
            "응답 불명확 · 주문 목록과 잔고를 대조하세요.",
        )
