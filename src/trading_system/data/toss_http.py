import gzip
import http.client
import json
import zlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from os import environ
from pathlib import Path
from random import random
from threading import Event, Lock
from time import monotonic
from typing import Protocol, cast
from urllib.parse import urlencode

from dotenv import dotenv_values

from trading_system.data.types import DataCanceled, DataError

HOST = "openapi.tossinvest.com"
TOKEN_PATH = "/oauth2/token"


@dataclass(frozen=True, slots=True, repr=False)
class TossCredentials:
    client_id: str
    client_secret: str

    @classmethod
    def load(cls, home: Path) -> "TossCredentials | None":
        local = dotenv_values(home / ".env", interpolate=False, encoding="utf-8-sig")
        client_id = environ.get("TOSS_CLIENT_ID", local.get("TOSS_CLIENT_ID") or "").strip()
        secret = environ.get("TOSS_CLIENT_SECRET", local.get("TOSS_CLIENT_SECRET") or "").strip()
        return cls(client_id, secret) if client_id and secret else None


@dataclass(frozen=True, slots=True)
class HttpResponse:
    status: int
    headers: Mapping[str, str]
    body: bytes


class Transport(Protocol):
    def __call__(
        self, method: str, target: str, headers: dict[str, str], body: bytes | None
    ) -> HttpResponse: ...


def https_request(
    method: str, target: str, headers: dict[str, str], body: bytes | None
) -> HttpResponse:
    connection = http.client.HTTPSConnection(HOST, timeout=12)
    try:
        connection.request(method, target, body, headers)
        response = connection.getresponse()
        return HttpResponse(
            response.status,
            {key.lower(): value for key, value in response.getheaders()},
            response.read(),
        )
    finally:
        connection.close()


class TossHttpError(DataError):
    def __init__(self, status: int, operation: str) -> None:
        self.status = status
        explanation = {
            400: "요청 형식 또는 조회 조건을 확인하세요.",
            401: "키 상태 또는 토큰 만료를 확인하세요.",
            403: "WTS 허용 IP와 사용 권한을 확인하세요.",
            404: "해당 종목 또는 데이터가 없습니다.",
            429: "호출 한도에 도달했습니다. 잠시 후 다시 실행하세요.",
        }.get(status, "토스증권 응답을 처리하지 못했습니다.")
        super().__init__(f"{operation} HTTP {status}. {explanation}")


@dataclass(frozen=True, slots=True, repr=False)
class AccessToken:
    value: str
    expires_at: float


def json_object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise DataError("토스증권 응답에서 JSON 객체를 찾을 수 없습니다.")
    return cast(dict[str, object], value)


class TossClient:
    def __init__(
        self,
        credentials: TossCredentials,
        transport: Transport = https_request,
        *,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._credentials = credentials
        self._transport = transport
        self._clock = clock
        self._token: AccessToken | None = None
        self._token_lock = Lock()
        self._next_request: dict[str, float] = {}

    @staticmethod
    def _wait(stop: Event, seconds: float) -> None:
        if stop.wait(max(0, seconds)):
            raise DataCanceled("수집을 중지했습니다.")

    @staticmethod
    def _retry_delay(response: HttpResponse, attempt: int) -> float:
        try:
            advised = float(response.headers.get("retry-after", "0"))
        except ValueError:
            advised = 0
        return max(advised, (1.0, 2.0, 4.0)[attempt]) + random() * 0.2

    def _request(
        self,
        method: str,
        target: str,
        headers: dict[str, str],
        stop: Event,
        body: bytes | None = None,
        *,
        group: str,
        attempts: int = 3,
    ) -> HttpResponse:
        interval = 1.0 if group == "master" else 0.25
        for attempt in range(attempts):
            self._wait(stop, self._next_request.get(group, 0) - self._clock())
            self._next_request[group] = self._clock() + interval
            try:
                response = self._transport(
                    method, target, {**headers, "Accept-Encoding": "gzip"}, body
                )
            except (OSError, http.client.HTTPException) as error:
                if method != "GET" or attempt == attempts - 1:
                    raise DataError(
                        "토스증권 연결에 실패했습니다. 네트워크 상태를 확인하세요."
                    ) from error
                self._wait(stop, 2**attempt)
                continue

            if response.headers.get("x-ratelimit-remaining") == "0":
                try:
                    reset = float(response.headers.get("x-ratelimit-reset", "1"))
                except ValueError:
                    reset = 1
                self._next_request[group] = max(self._next_request[group], self._clock() + reset)

            retry = response.status == 429 or (method == "GET" and 500 <= response.status < 600)
            if retry and attempt < attempts - 1:
                delay = self._retry_delay(response, attempt)
                if delay <= 30:
                    self._wait(stop, delay)
                    continue
            if response.headers.get("content-encoding", "").strip().lower() == "gzip":
                try:
                    response = replace(response, body=gzip.decompress(response.body))
                except (OSError, EOFError, zlib.error) as error:
                    raise DataError("토스증권 응답의 gzip 압축을 풀 수 없습니다.") from error
            return response
        raise AssertionError("request loop exhausted")

    @staticmethod
    def _decode(response: HttpResponse) -> dict[str, object]:
        try:
            return json_object(json.loads(response.body))
        except (ValueError, UnicodeError) as error:
            raise DataError("토스증권 응답을 JSON으로 읽을 수 없습니다.") from error

    def _access_token(self, stop: Event) -> AccessToken:
        now = self._clock()
        if self._token is not None and now < self._token.expires_at:
            return self._token
        response = self._request(
            "POST",
            TOKEN_PATH,
            {"Content-Type": "application/x-www-form-urlencoded"},
            stop,
            urlencode(
                {
                    "grant_type": "client_credentials",
                    "client_id": self._credentials.client_id,
                    "client_secret": self._credentials.client_secret,
                }
            ).encode("ascii"),
            group="auth",
        )
        if response.status != 200:
            raise TossHttpError(response.status, "토큰 발급")
        payload = self._decode(response)
        value, seconds = payload.get("access_token"), payload.get("expires_in")
        if not isinstance(value, str) or not value or type(seconds) is not int or seconds <= 0:
            raise DataError("토스증권 토큰의 형식 또는 만료 시간을 확인할 수 없습니다.")
        self._token = AccessToken(value, now + seconds - min(60, seconds / 2))
        return self._token

    def bearer_token(self, stop: Event) -> str:
        with self._token_lock:
            return self._access_token(stop).value

    def discard_token(self) -> None:
        with self._token_lock:
            self._token = None

    def get(
        self,
        path: str,
        params: Mapping[str, str | int],
        *,
        group: str,
        stop: Event,
        account_seq: int | None = None,
    ) -> tuple[object, bytes]:
        target = f"{path}?{urlencode(params)}" if params else path
        headers = {"Authorization": f"Bearer {self.bearer_token(stop)}"}
        if account_seq is not None:
            headers["X-Tossinvest-Account"] = str(account_seq)
        response = self._request("GET", target, headers, stop, group=group)
        if response.status == 401 and b"expired-token" in response.body:
            self.discard_token()
            headers["Authorization"] = f"Bearer {self.bearer_token(stop)}"
            response = self._request("GET", target, headers, stop, group=group)
        if response.status != 200:
            if response.status == 401:
                self.discard_token()
            raise TossHttpError(response.status, "데이터 조회")
        payload = self._decode(response)
        if "result" not in payload:
            raise DataError("토스증권 응답에 result 항목이 없습니다.")
        return payload["result"], response.body

    def post_once(
        self, path: str, body: Mapping[str, object], *, account_seq: int, stop: Event
    ) -> object:
        headers = {
            "Authorization": f"Bearer {self.bearer_token(stop)}",
            "X-Tossinvest-Account": str(account_seq),
            "Content-Type": "application/json",
        }
        response = self._request(
            "POST", path, headers, stop, json.dumps(body).encode("utf-8"), group="order", attempts=1
        )
        if response.status != 200:
            raise TossHttpError(response.status, "주문 요청")
        payload = self._decode(response)
        if "result" not in payload:
            raise DataError("토스증권 주문 응답에 result 항목이 없습니다.")
        return payload["result"]
