import json
from dataclasses import dataclass
from threading import Event, Lock, Thread
from time import monotonic

from websockets.exceptions import InvalidStatus, WebSocketException
from websockets.sync.client import connect

from trading_system.data.toss_http import TossClient, json_object
from trading_system.data.types import DataError

URL = "wss://openapi-ws.tossinvest.com/ws/v1"


@dataclass(frozen=True, slots=True)
class StreamUpdate:
    status: str
    revision: int


def classify_frame(frame: str | bytes, account_seq: int) -> str:
    try:
        message = json_object(json.loads(frame))
    except (ValueError, UnicodeError) as error:
        raise DataError("주문 이벤트 형식을 확인할 수 없습니다.") from error
    topic = f"personal:order:{account_seq}"
    kind = message.get("type")
    if kind == "subscriptions":
        accepted = message.get("subscribed")
        return "ready" if isinstance(accepted, list) and topic in accepted else "denied"
    if kind == "message" and message.get("topic") == topic:
        data = json_object(message.get("data"))
        if str(data.get("accountSeq")) == str(account_seq):
            order = json_object(data.get("order"))
            if isinstance(order.get("orderId"), str) and order["orderId"]:
                return "order"
    if kind == "error":
        code = json_object(message.get("error")).get("code")
        return "renew" if code == "auth-revoked" else "retry"
    return "ignore"


class OrderStream:
    def __init__(self, client: TossClient, account_seq: int) -> None:
        self.client = client
        self.account_seq = account_seq
        self._lock = Lock()
        self._stop = Event()
        self._lease = monotonic()
        self._status = "연결 중"
        self._revision = 0
        self._worker = Thread(target=self._run, daemon=True, name="toss-live-order-events")
        self._worker.start()

    def observe(self) -> StreamUpdate:
        with self._lock:
            self._lease = monotonic()
            return StreamUpdate(self._status, self._revision)

    def close(self) -> None:
        self._stop.set()

    def _active(self) -> bool:
        with self._lock:
            return not self._stop.is_set() and monotonic() - self._lease < 30

    def _update(self, status: str, *, refresh: bool = False) -> None:
        with self._lock:
            self._status = status
            if refresh:
                self._revision += 1

    def _run(self) -> None:
        delay = 1
        while self._active():
            try:
                token = self.client.bearer_token(self._stop)
                with connect(
                    URL,
                    additional_headers={"Authorization": f"Bearer {token}"},
                    open_timeout=8,
                    close_timeout=2,
                    ping_interval=60,
                    ping_timeout=10,
                    max_size=262_144,
                ) as socket:
                    socket.send(
                        json.dumps([{"type": "personal:order", "codes": [str(self.account_seq)]}])
                    )
                    ack_deadline = monotonic() + 10
                    ready = False
                    while self._active():
                        if not ready and monotonic() > ack_deadline:
                            raise DataError("주문 채널 구독 확인 시간이 초과되었습니다.")
                        try:
                            frame = socket.recv(timeout=1)
                        except TimeoutError:
                            continue
                        event = classify_frame(frame, self.account_seq)
                        if event == "ready":
                            ready = True
                            delay = 1
                            self._update("연결됨", refresh=True)
                        elif event == "order" and ready:
                            self._update("연결됨", refresh=True)
                        elif event == "denied":
                            self._update("주문 채널 구독 거절")
                            return
                        elif event in {"renew", "retry"}:
                            if event == "renew":
                                self.client.discard_token()
                            break
            except InvalidStatus as error:
                if error.response.status_code == 401:
                    self.client.discard_token()
                if error.response.status_code == 403:
                    self._update("접근 거절 · API 권한과 허용 IP 확인")
                    return
            except (OSError, WebSocketException, DataError):
                pass
            if self._active():
                self._update("재연결 대기")
                self._stop.wait(delay)
                delay = min(delay * 2, 15)
        self._update("연결 종료")
