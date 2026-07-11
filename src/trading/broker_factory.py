"""config.yaml의 trading.broker에 따라 알맞은 브로커 인스턴스를 생성합니다."""
from __future__ import annotations

from src.trading.base_broker import BaseBroker
from src.utils.config_loader import Config


def get_broker(broker_type: str | None = None) -> BaseBroker:
    cfg = Config()
    broker_type = broker_type if broker_type is not None else cfg.get("trading.broker", "kis")

    if broker_type == "kis":
        from src.trading.kis_broker import KISBroker

        return KISBroker()

    if broker_type == "alpaca":
        from src.trading.alpaca_broker import AlpacaBroker

        return AlpacaBroker()

    raise ValueError(f"지원하지 않는 broker입니다: {broker_type}")
