"""트레이딩 계층.

외부 사용 예:
    from src.trading import get_broker, TradingExecutor

    broker = get_broker()  # config.yaml trading.broker 기준
    executor = TradingExecutor(
        classifier=clf, regressor=reg, feature_engineer=fe,
        data_collector=collector, broker=broker,
        tickers=["AAPL", "MSFT"], feature_columns=[...],
    )
    executor.run_once()          # 1회 실행
    executor.run_loop()          # 반복 실행 (Ctrl+C로 중단)
"""
from src.trading.base_broker import BaseBroker, OrderResult
from src.trading.broker_factory import get_broker
from src.trading.trading_executor import TradingExecutor

__all__ = ["BaseBroker", "OrderResult", "get_broker", "TradingExecutor"]
