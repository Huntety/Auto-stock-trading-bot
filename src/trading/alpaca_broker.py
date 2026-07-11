"""
Alpaca Trading API 연동 브로커.

alpaca-py SDK(TradingClient)를 사용합니다. paper=True면 모의투자 서버,
False면 실전 서버로 자동 연결됩니다 (엔드포인트가 다를 뿐 코드는 동일 —
config.yaml의 trading.mode만 바꾸면 모의투자 <-> 실전 전환이 됩니다).

시세 조회는 data_collector.us_collector.USDataCollector와 동일하게
Alpaca Market Data API를 사용합니다 (계정 하나로 데이터+매매 일원화).
"""
from __future__ import annotations

from src.trading.base_broker import BaseBroker, OrderResult
from src.utils.config_loader import Config


class AlpacaBroker(BaseBroker):
    """Alpaca 계정으로 조회/주문을 실행하는 브로커."""

    def __init__(self, paper: bool | None = None):
        cfg = Config()
        if paper is None:
            paper = cfg.get("trading.mode", "paper") == "paper"
        super().__init__(paper=paper)

        self._trading_client = None
        self._data_client = None

        self.logger.info(
            f"AlpacaBroker 초기화: {'모의투자(paper)' if paper else '⚠️ 실전투자(live)'} 모드"
        )

    # ---- 클라이언트 지연 초기화 ----

    def _get_trading_client(self):
        if self._trading_client is not None:
            return self._trading_client

        try:
            from alpaca.trading.client import TradingClient
        except ImportError as e:
            raise ImportError(
                "alpaca-py가 설치되어 있지 않습니다. 'pip install alpaca-py' 로 설치하세요."
            ) from e

        api_key, secret_key = self._get_credentials()
        self._trading_client = TradingClient(api_key, secret_key, paper=self.paper)
        return self._trading_client

    def _get_data_client(self):
        if self._data_client is not None:
            return self._data_client

        from alpaca.data.historical import StockHistoricalDataClient

        api_key, secret_key = self._get_credentials()
        self._data_client = StockHistoricalDataClient(api_key, secret_key)
        return self._data_client

    @staticmethod
    def _get_credentials() -> tuple[str, str]:
        api_key = Config.env("ALPACA_API_KEY")
        secret_key = Config.env("ALPACA_SECRET_KEY")
        if not api_key or not secret_key:
            raise RuntimeError(
                "ALPACA_API_KEY / ALPACA_SECRET_KEY가 .env에 설정되어 있지 않습니다."
            )
        return api_key, secret_key

    # ---- BaseBroker 인터페이스 구현 ----

    def get_cash(self) -> float:
        account = self._get_trading_client().get_account()
        return float(account.cash)

    def get_positions(self) -> dict[str, float]:
        positions = self._get_trading_client().get_all_positions()
        return {p.symbol: float(p.qty) for p in positions}

    def get_current_price(self, symbol: str) -> float:
        from alpaca.data.requests import StockLatestTradeRequest

        client = self._get_data_client()
        request = StockLatestTradeRequest(symbol_or_symbols=symbol)
        latest = client.get_stock_latest_trade(request)
        return float(latest[symbol].price)

    def place_market_order(self, symbol: str, side: str, shares: float) -> OrderResult:
        from alpaca.trading.enums import OrderSide, TimeInForce
        from alpaca.trading.requests import MarketOrderRequest

        if side not in ("buy", "sell"):
            raise ValueError(f"side는 'buy' 또는 'sell'이어야 합니다: {side}")

        order_side = OrderSide.BUY if side == "buy" else OrderSide.SELL
        request = MarketOrderRequest(
            symbol=symbol,
            qty=shares,
            side=order_side,
            time_in_force=TimeInForce.DAY,
        )

        client = self._get_trading_client()
        order = client.submit_order(request)

        result = OrderResult(
            order_id=str(order.id),
            symbol=symbol,
            side=side,
            shares=shares,
            status=str(order.status),
            filled_price=float(order.filled_avg_price) if order.filled_avg_price else None,
        )
        self.logger.info(
            f"주문 실행: {side.upper()} {symbol} {shares}주 -> 상태: {result.status}"
        )
        return result

    def is_market_open(self) -> bool:
        clock = self._get_trading_client().get_clock()
        return bool(clock.is_open)
