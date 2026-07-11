"""
한국투자증권(KIS) Open API 연동 브로커.

alpaca-py 같은 공식 파이썬 SDK가 없어서 REST API를 requests로 직접
호출합니다. 실전/모의투자는 도메인(base_url)과 tr_id가 다를 뿐 나머지
로직은 동일합니다 (config.yaml의 trading.mode만 바꾸면 전환됨).

인증 흐름:
    1) POST /oauth2/tokenP 로 access_token 발급 (유효기간 약 24시간, 캐싱해서 재사용)
    2) 주문(POST)에는 추가로 /uapi/hashkey 로 발급한 hashkey가 필요
    3) 모든 요청 헤더에 appkey/appsecret/tr_id/authorization(Bearer) 포함

참고: KIS는 국내주식 tr_id가 "실전 T로 시작 / 모의 V로 시작"하는 규칙이
있고, 모의투자 tr_id가 개편된 이력이 있습니다(VTTC0802U/VTTC0801U ->
VTTC0012U/VTTC0011U). 코드에 하드코딩하지 않고 config.yaml(trading.kis)
에서 관리하므로, 주문이 실패하면 코드 수정 없이 config.yaml만 KIS
Developers 포털(https://apiportal.koreainvestment.com) 최신값으로 갱신하세요.
"""
from __future__ import annotations

import time
from datetime import datetime

import requests

from src.trading.base_broker import BaseBroker, OrderResult
from src.utils.config_loader import Config


class KISBroker(BaseBroker):
    """한국투자증권 REST API로 조회/주문을 실행하는 브로커."""

    def __init__(self, paper: bool | None = None):
        cfg = Config()
        if paper is None:
            paper = cfg.get("trading.mode", "paper") == "paper"
        super().__init__(paper=paper)

        self.base_url = cfg.get(
            "trading.kis.paper_base_url" if paper else "trading.kis.real_base_url"
        )
        if not self.base_url:
            raise RuntimeError(
                "config.yaml의 trading.kis.paper_base_url/real_base_url이 설정되어 있지 않습니다."
            )

        tr_id_cfg = cfg.get("trading.kis.tr_id", {})
        suffix = "paper" if paper else "real"
        self._tr_id = {
            "order_buy": tr_id_cfg.get(f"order_buy_{suffix}"),
            "order_sell": tr_id_cfg.get(f"order_sell_{suffix}"),
            "balance": tr_id_cfg.get(f"balance_{suffix}"),
            "price": tr_id_cfg.get("current_price"),
        }
        missing_tr_ids = [k for k, v in self._tr_id.items() if not v]
        if missing_tr_ids:
            raise RuntimeError(
                f"config.yaml의 trading.kis.tr_id에 다음 항목이 없습니다: {missing_tr_ids}"
            )

        self.app_key = Config.env("KIS_APP_KEY")
        self.app_secret = Config.env("KIS_APP_SECRET")
        account_no = Config.env("KIS_ACCOUNT_NO")
        if not self.app_key or not self.app_secret or not account_no:
            raise RuntimeError(
                "KIS_APP_KEY / KIS_APP_SECRET / KIS_ACCOUNT_NO가 .env에 설정되어 있지 않습니다."
            )
        # 계좌번호는 "앞 8자리(종합계좌번호) + 뒤 2자리(상품코드)" 10자리 형식
        # (하이픈이 있으면 제거하고 파싱)
        clean_account = account_no.replace("-", "")
        self.cano = clean_account[:8]
        self.acnt_prdt_cd = clean_account[8:10] or "01"

        self._access_token: str | None = None
        self._token_issued_at: float = 0.0
        self._token_ttl_sec = 23 * 60 * 60  # 공식 유효기간은 24h, 여유를 두고 23h로 캐싱

        # KIS는 초당 호출 건수 제한이 있고(공식: 실전 20건/초, 모의 5건/초),
        # 종목을 여러 개 순회하며 호출이 몰리면 초당 거래건수 초과 에러가 납니다.
        # KIS는 이 종류 에러가 msg_cd로 여러 개 존재합니다 (예: EGW00201은
        # API 게이트웨이 레벨, EGW00215는 "원장"(계좌 원장 시스템) 레벨 제한).
        # 종목 수가 늘어날수록 이런 새로운 코드가 더 나올 수 있어서, 하드코딩된
        # 코드 하나만 보지 않고 목록으로 관리합니다 - 새 코드를 만나면
        # 여기 리스트에 추가하기만 하면 됩니다.
        self._rate_limit_error_codes = set(
            cfg.get("trading.kis.rate_limit_error_codes", ["EGW00201", "EGW00215"])
        )
        # 게다가 모의투자 서버는 다른 사용자와 공유되는 인프라라(KIS 공지) 우리가
        # 간격을 지켜도 서버 혼잡으로 가끔 걸릴 수 있어, 아래 두 가지를 함께 적용합니다:
        #   1) _throttle(): 매 호출 전 최소 간격 강제
        #   2) _send_with_retry(): EGW00201이 떠도 즉시 실패시키지 않고 잠깐 대기 후 재시도
        self._min_request_interval_sec = cfg.get("trading.kis.min_request_interval_sec", 0.3)
        self._last_request_at: float = 0.0
        self._rate_limit_max_retries = cfg.get("trading.kis.rate_limit_max_retries", 3)
        self._rate_limit_backoff_sec = cfg.get("trading.kis.rate_limit_backoff_sec", 1.0)

        # 같은 판단 사이클 안에서 get_cash/get_positions/get_total_equity가
        # 각자 잔고조회 API를 부르지 않도록 짧게 캐싱합니다 (호출 횟수 절감).
        self._balance_cache: dict | None = None
        self._balance_cache_at: float = 0.0
        self._balance_cache_ttl_sec = cfg.get("trading.kis.balance_cache_ttl_sec", 5.0)

        self.logger.info(
            f"KISBroker 초기화: {'모의투자(paper)' if paper else '⚠️ 실전투자(live)'} 모드, "
            f"계좌 {self.cano}-{self.acnt_prdt_cd}"
        )

    def _throttle(self) -> None:
        """직전 API 호출로부터 최소 간격이 지날 때까지 대기합니다 (초당 호출제한 방지)."""
        elapsed = time.time() - self._last_request_at
        wait = self._min_request_interval_sec - elapsed
        if wait > 0:
            time.sleep(wait)
        self._last_request_at = time.time()

    def _send_with_retry(self, method: str, url: str, context: str, **kwargs) -> requests.Response:
        """스로틀링을 적용해 요청을 보내고, 초당 거래건수 초과 계열 에러
        (self._rate_limit_error_codes에 등록된 msg_cd)면 지수적으로 대기
        시간을 늘려가며 자동 재시도합니다. 그 외 에러는 재시도 없이 즉시
        응답을 반환하고(호출부의 _raise_for_kis_error가 판단), 재시도를
        모두 소진해도 여전히 rate limit이면 마지막 응답을 그대로 반환합니다.
        """
        last_response = None
        for attempt in range(self._rate_limit_max_retries + 1):
            self._throttle()
            res = requests.request(method, url, **kwargs)
            last_response = res

            msg_cd = None
            try:
                msg_cd = res.json().get("msg_cd")
            except ValueError:
                pass  # 응답이 JSON이 아니면 rate limit 여부를 알 수 없음 -> 그대로 반환

            is_rate_limited = msg_cd in self._rate_limit_error_codes

            if not is_rate_limited or attempt >= self._rate_limit_max_retries:
                return res

            wait = self._rate_limit_backoff_sec * (attempt + 1)
            self.logger.warning(
                f"{context}: 초당 거래건수 초과({msg_cd}) - {wait:.1f}초 후 재시도 "
                f"({attempt + 1}/{self._rate_limit_max_retries})"
            )
            time.sleep(wait)

        return last_response

    # ---- 인증 ----

    def _get_access_token(self) -> str:
        """access_token을 발급받거나, 캐시된 유효한 토큰을 재사용합니다."""
        now = time.time()
        if self._access_token and (now - self._token_issued_at) < self._token_ttl_sec:
            return self._access_token

        url = f"{self.base_url}/oauth2/tokenP"
        body = {
            "grant_type": "client_credentials",
            "appkey": self.app_key,
            "appsecret": self.app_secret,
        }
        res = self._send_with_retry(
            "post", url, "토큰 발급",
            json=body, headers={"content-type": "application/json"},
        )
        self._raise_for_kis_error(res, "토큰 발급")

        self._access_token = res.json()["access_token"]
        self._token_issued_at = now
        self.logger.info("access_token 발급 완료")
        return self._access_token

    def _get_hashkey(self, body: dict) -> str:
        """주문(POST) 요청 시 필요한 해시키를 발급받습니다 (요청 변조 방지용)."""
        url = f"{self.base_url}/uapi/hashkey"
        headers = {
            "content-Type": "application/json",
            "appKey": self.app_key,
            "appSecret": self.app_secret,
        }
        res = self._send_with_retry("post", url, "해시키 발급", json=body, headers=headers)
        self._raise_for_kis_error(res, "해시키 발급")
        return res.json()["HASH"]

    def _headers(self, tr_id: str, hashkey: str | None = None) -> dict:
        headers = {
            "content-type": "application/json",
            "authorization": f"Bearer {self._get_access_token()}",
            "appkey": self.app_key,
            "appsecret": self.app_secret,
            "tr_id": tr_id,
            "custtype": "P",  # 개인
        }
        if hashkey:
            headers["hashkey"] = hashkey
        return headers

    @staticmethod
    def _raise_for_kis_error(res: requests.Response, context: str) -> None:
        if res.status_code != 200:
            raise RuntimeError(f"KIS API 오류 ({context}): HTTP {res.status_code} - {res.text}")
        body = res.json()
        # 주문/조회 API는 성공해도 rt_cd가 없는 응답(토큰 발급 등)이 있어 존재할 때만 체크
        if "rt_cd" in body and body["rt_cd"] != "0":
            raise RuntimeError(
                f"KIS API 오류 ({context}): {body.get('msg_cd')} - {body.get('msg1')}"
            )

    # ---- BaseBroker 인터페이스 구현 ----

    def get_cash(self) -> float:
        balance = self._fetch_balance()
        # output2[0]의 예수금총금액(dnca_tot_amt)을 매수가능 현금으로 사용
        summary = balance["output2"][0]
        return float(summary["dnca_tot_amt"])

    def get_positions(self) -> dict[str, float]:
        balance = self._fetch_balance()
        positions = {}
        for item in balance["output1"]:
            qty = float(item["hldg_qty"])
            if qty > 0:
                positions[item["pdno"]] = qty
        return positions

    def get_total_equity(self) -> float:
        """총평가금액(예수금+보유종목 평가액)을 잔고조회 응답에서 바로 가져옵니다.

        BaseBroker의 기본 구현은 get_positions()로 종목을 나열한 뒤 종목마다
        get_current_price()를 또 호출해서 평가하는데, 이러면 API 호출이
        '잔고조회 1번 + 보유종목 수만큼 현재가조회'로 계속 불어나 초당 호출
        제한(EGW00201)에 훨씬 취약해집니다. KIS 잔고조회 응답에는 이미
        총평가금액(output2의 tot_evlu_amt)이 포함되어 있으므로, 이 값을
        그대로 써서 추가 API 호출 없이 계산합니다.
        """
        balance = self._fetch_balance()
        summary = balance["output2"][0]
        return float(summary["tot_evlu_amt"])

    def _fetch_balance(self, force_refresh: bool = False) -> dict:
        """잔고를 조회합니다. 짧은 시간(기본 5초) 안에 재호출되면 캐시를 재사용해서
        같은 사이클 안에서 get_cash/get_positions/get_total_equity가 각자
        API를 부르는 걸 막습니다 (호출 횟수 절감 -> 초당 호출제한 완화).
        """
        now = time.time()
        if (
            not force_refresh
            and self._balance_cache is not None
            and (now - self._balance_cache_at) < self._balance_cache_ttl_sec
        ):
            return self._balance_cache

        url = f"{self.base_url}/uapi/domestic-stock/v1/trading/inquire-balance"
        params = {
            "CANO": self.cano,
            "ACNT_PRDT_CD": self.acnt_prdt_cd,
            "AFHR_FLPR_YN": "N",
            "OFL_YN": "",
            "INQR_DVSN": "01",
            "UNPR_DVSN": "01",
            "FUND_STTL_ICLD_YN": "N",
            "FNCG_AMT_AUTO_RDPT_YN": "N",
            "PRCS_DVSN": "00",
            "CTX_AREA_FK100": "",
            "CTX_AREA_NK100": "",
        }
        headers = self._headers(self._tr_id["balance"])
        res = self._send_with_retry("get", url, "잔고조회", headers=headers, params=params)
        self._raise_for_kis_error(res, "잔고조회")

        self._balance_cache = res.json()
        self._balance_cache_at = now
        return self._balance_cache

    def get_current_price(self, symbol: str) -> float:
        url = f"{self.base_url}/uapi/domestic-stock/v1/quotations/inquire-price"
        params = {"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": symbol}
        headers = self._headers(self._tr_id["price"])
        res = self._send_with_retry("get", url, "현재가조회", headers=headers, params=params)
        self._raise_for_kis_error(res, "현재가조회")
        return float(res.json()["output"]["stck_prpr"])

    def place_market_order(self, symbol: str, side: str, shares: float) -> OrderResult:
        if side not in ("buy", "sell"):
            raise ValueError(f"side는 'buy' 또는 'sell'이어야 합니다: {side}")

        tr_id = self._tr_id["order_buy"] if side == "buy" else self._tr_id["order_sell"]

        body = {
            "CANO": self.cano,
            "ACNT_PRDT_CD": self.acnt_prdt_cd,
            "PDNO": symbol,
            "ORD_DVSN": "01",  # 01: 시장가 주문
            "ORD_QTY": str(int(shares)),
            "ORD_UNPR": "0",  # 시장가는 0으로 입력
        }
        hashkey = self._get_hashkey(body)
        headers = self._headers(tr_id, hashkey=hashkey)

        url = f"{self.base_url}/uapi/domestic-stock/v1/trading/order-cash"
        res = self._send_with_retry("post", url, f"{side} 주문", headers=headers, json=body)
        self._raise_for_kis_error(res, f"{side} 주문")

        output = res.json()["output"]
        result = OrderResult(
            order_id=output.get("ODNO", ""),
            symbol=symbol,
            side=side,
            shares=shares,
            status="submitted",  # 시장가 주문 접수 시점 상태. 체결 확인은 별도 조회 필요
            filled_price=None,
        )
        self.logger.info(f"주문 접수: {side.upper()} {symbol} {int(shares)}주 -> 주문번호 {result.order_id}")
        # 주문이 체결되면 잔고가 바뀌므로 캐시를 무효화 (다음 조회 시 최신 잔고를 다시 받아옴)
        self._balance_cache = None
        return result

    def is_market_open(self) -> bool:
        """국내 정규장(09:00~15:30, 평일) 여부를 시간 기준으로만 판단합니다.

        주의 1: 서버가 어느 시간대에서 돌아가든(UTC 등) 항상 한국(Asia/Seoul)
        시간 기준으로 계산합니다 (naive datetime.now()는 서버 시간대를 그대로
        쓰기 때문에 UTC 서버에서 실행하면 완전히 틀린 판단을 하게 됩니다).
        주의 2: 공휴일/임시휴장은 반영하지 않는 단순화된 구현입니다. 더 정확하게
        하려면 KIS의 국내휴장일조회 API를 추가로 연동해야 합니다 (TODO).
        """
        from zoneinfo import ZoneInfo

        now = datetime.now(ZoneInfo("Asia/Seoul"))
        if now.weekday() >= 5:  # 5=토요일, 6=일요일
            return False

        market_open = now.replace(hour=9, minute=0, second=0, microsecond=0)
        market_close = now.replace(hour=15, minute=30, second=0, microsecond=0)
        return market_open <= now <= market_close
