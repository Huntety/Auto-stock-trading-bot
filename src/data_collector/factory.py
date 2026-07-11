"""
config.yaml의 market.target 값에 따라 알맞은 BaseDataCollector 구현체를
생성해주는 팩토리 함수.

다른 모든 코드(features, models, backtest)는 이 함수가 반환한 객체를
BaseDataCollector 타입으로만 다루면 되고, 내부가 KR인지 US인지는
신경 쓸 필요가 없습니다.
"""
from __future__ import annotations

from src.data_collector.base_collector import BaseDataCollector
from src.utils.config_loader import Config


def get_collector(market: str | None = None) -> BaseDataCollector:
    """시장 코드에 맞는 데이터 수집기 인스턴스를 반환합니다.

    Args:
        market: "kr" 또는 "us". None이면 config.yaml의 market.target을 사용.
    """
    cfg = Config()
    market = market if market is not None else cfg.get("market.target")
    cache_dir = cfg.get("data.cache_dir", "data/")

    if market == "us":
        from src.data_collector.us_collector import USDataCollector

        return USDataCollector(cache_dir=cache_dir)

    if market == "kr":
        from src.data_collector.kr_collector import KRDataCollector

        return KRDataCollector(cache_dir=cache_dir)

    raise ValueError(f"지원하지 않는 market입니다: {market} (kr 또는 us만 가능)")
