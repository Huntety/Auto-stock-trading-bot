"""
모든 브로커 연동 클래스가 상속받는 추상 베이스 클래스.

이 인터페이스만 지키면 Alpaca 외에 다른 브로커(한국투자증권 KIS 등)를
추가해도 TradingExecutor는 전혀 수정할 필요가 없습니다.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from src.utils.logger import get_logger


@dataclass
class OrderResult:
    """주문 실행 결과 (성공/실패 공통 반환 형태)."""

    order_id: str
    symbol: str
    side: str  # "buy" 또는 "sell"
    shares: float
    status: str  # "filled", "pending", "rejected" 등 브로커 상태를 문자열로 통일
    filled_price: float | None = None


class BaseBroker(ABC):
    """실전/모의투자 브로커 연동 공통 인터페이스."""

    def __init__(self, paper: bool = True):
        self.paper = paper
        self.logger = get_logger(self.__class__.__name__)

    @abstractmethod
    def get_cash(self) -> float:
        """매수 가능한 현금(구매력)을 반환합니다."""
        raise NotImplementedError

    @abstractmethod
    def get_positions(self) -> dict[str, float]:
        """{종목코드: 보유수량} 형태로 현재 포지션을 반환합니다."""
        raise NotImplementedError

    @abstractmethod
    def get_current_price(self, symbol: str) -> float:
        """종목의 최근 체결가(또는 호가 중간값)를 반환합니다."""
        raise NotImplementedError

    @abstractmethod
    def place_market_order(self, symbol: str, side: str, shares: float) -> OrderResult:
        """시장가 주문을 실행합니다. side는 'buy' 또는 'sell'."""
        raise NotImplementedError

    @abstractmethod
    def is_market_open(self) -> bool:
        """현재 시장이 열려있는지 확인합니다."""
        raise NotImplementedError

    def get_total_equity(self) -> float:
        """현금 + 보유 포지션 평가액. 기본 구현은 get_cash()와 get_positions()를
        조합해서 계산하며, 포지션 평가에 get_current_price()를 사용합니다.
        브로커 API가 총자산을 직접 제공하면 하위 클래스에서 오버라이드하세요.
        """
        cash = self.get_cash()
        positions_value = sum(
            shares * self.get_current_price(symbol)
            for symbol, shares in self.get_positions().items()
        )
        return cash + positions_value
