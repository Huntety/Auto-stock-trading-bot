"""데이터 수집 계층.

외부에서는 get_collector()만 알면 됩니다:
    from src.data_collector import get_collector
    collector = get_collector()  # config.yaml market.target 기준
    df = collector.fetch_with_cache("AAPL", "2020-01-01")
"""
from src.data_collector.base_collector import BaseDataCollector
from src.data_collector.factory import get_collector

__all__ = ["BaseDataCollector", "get_collector"]
