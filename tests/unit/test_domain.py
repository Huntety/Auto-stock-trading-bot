from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from trading_system.domain.market import DailyBar, Instrument, Market, TradingStatus
from trading_system.domain.trading import OrderRequest, Side


def test_bar_tracks_availability_and_rejects_invalid_prices() -> None:
    known_at = datetime(2026, 1, 2, 7, tzinfo=UTC)
    bar = DailyBar(
        instrument=Instrument("005930", Market.KOSPI, "Sample", TradingStatus.ACTIVE),
        session=date(2026, 1, 2),
        available_at=known_at,
        collected_at=known_at + timedelta(minutes=10),
        source="test fixture",
        open=Decimal(100),
        high=Decimal(110),
        low=Decimal(95),
        close=Decimal(105),
        volume=1000,
    )

    with pytest.raises(ValueError, match="timezone"):
        replace(bar, available_at=known_at.replace(tzinfo=None))
    with pytest.raises(ValueError, match="precede"):
        replace(bar, collected_at=known_at - timedelta(minutes=1))
    with pytest.raises(ValueError, match="range"):
        replace(bar, close=Decimal(111))
    with pytest.raises(ValueError, match="finite"):
        replace(bar, adjustment_factor=Decimal("NaN"))


@pytest.mark.parametrize("quantity", [0, -1, True])
def test_order_rejects_invalid_share_quantity(quantity: int) -> None:
    with pytest.raises(ValueError, match="positive integer"):
        OrderRequest("test-1", "005930", Side.BUY, quantity, date(2026, 1, 2))


def test_order_rejects_nonfinite_limit() -> None:
    with pytest.raises(ValueError, match="finite"):
        OrderRequest("test-1", "005930", Side.BUY, 1, date(2026, 1, 2), Decimal("Infinity"))
