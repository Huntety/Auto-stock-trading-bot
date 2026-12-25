from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal

from trading_system.domain.backtest import BPS, ONE, ZERO, BacktestPolicy, Holding
from trading_system.domain.trading import Side

PERCENT = Decimal(100)


def fraction(value: float) -> Decimal:
    return Decimal(str(value)) / PERCENT


def cash_charge(notional: Decimal, bps: float) -> Decimal:
    return (notional * Decimal(str(bps)) / BPS).quantize(ONE, rounding=ROUND_HALF_UP)


def tick(price: Decimal) -> Decimal:
    for bound, step in (
        (2_000, 1),
        (5_000, 5),
        (20_000, 10),
        (50_000, 50),
        (200_000, 100),
        (500_000, 500),
    ):
        if price < bound:
            return Decimal(step)
    return Decimal(1000)


def round_tick(price: Decimal, rounding: str) -> Decimal:
    step = tick(price)
    return (price / step).to_integral_value(rounding=rounding) * step


def execution_price(reference: Decimal, side: Side, bps: float) -> Decimal:
    offset = Decimal(str(bps)) / BPS
    if side is Side.BUY:
        return round_tick(reference * (ONE + offset), ROUND_CEILING)
    return max(ONE, round_tick(reference * (ONE - offset), ROUND_FLOOR))


def price_band(previous_close: Decimal) -> tuple[Decimal, Decimal]:
    step = tick(previous_close)
    change = (previous_close * Decimal("0.3") / step).to_integral_value(rounding=ROUND_FLOOR) * step
    return (
        round_tick(previous_close - change, ROUND_CEILING),
        round_tick(previous_close + change, ROUND_FLOOR),
    )


@dataclass(slots=True)
class Portfolio:
    cash: Decimal
    holdings: dict[str, Holding] = field(default_factory=dict)
    marks: dict[str, Decimal] = field(default_factory=dict)
    unsettled: dict[int, Decimal] = field(default_factory=dict)

    @property
    def receivable(self) -> Decimal:
        return sum(self.unsettled.values(), ZERO)

    @property
    def exposure(self) -> Decimal:
        return sum(
            (self.marks[symbol] * holding.shares for symbol, holding in self.holdings.items()), ZERO
        )

    @property
    def equity(self) -> Decimal:
        return self.cash + self.receivable + self.exposure

    def settle(self, index: int) -> None:
        self.cash += self.unsettled.pop(index, ZERO)

    def allow_buy(
        self,
        symbol: str,
        price: Decimal,
        requested: int,
        policy: BacktestPolicy,
        sectors: Mapping[str, str],
    ) -> tuple[int, str]:
        if symbol in self.holdings:
            return 0, "이미 보유 중"
        if len(self.holdings) >= policy.max_positions:
            return 0, "최대 보유 종목 수"
        equity = self.equity
        sector = sectors.get(symbol)
        limits = {
            "종목별 비중 한도": equity * fraction(policy.max_symbol_pct),
            "총노출 한도": equity * fraction(policy.max_exposure_pct) - self.exposure,
            "가용 현금·현금 비중 한도": self.cash - equity * fraction(policy.cash_reserve_pct),
        }
        if policy.max_sector_pct:
            if not sector or any(code not in sectors for code in self.holdings):
                return 0, "시점 검증 산업 분류 누락"
            invested = sum(
                (
                    self.marks[code] * holding.shares
                    for code, holding in self.holdings.items()
                    if sectors[code] == sector
                ),
                ZERO,
            )
            limits["산업군 비중 한도"] = equity * fraction(policy.max_sector_pct) - invested
        reason, cap = min(limits.items(), key=lambda item: item[1])
        quantity = min(requested, max(0, int(cap // price)))

        # Fees are rounded per execution; ensure limits also hold on the post-fee equity.
        # Buying exposure is conservatively valued at the executable price for this check.
        def fits(shares: int) -> bool:
            value = price * shares
            fee = cash_charge(value, policy.buy_fee_bps)
            net_equity = equity - fee
            reserved = net_equity * fraction(policy.cash_reserve_pct)
            if self.cash - value - fee < reserved:
                return False
            if value > net_equity * fraction(policy.max_symbol_pct):
                return False
            if self.exposure + value > net_equity * fraction(policy.max_exposure_pct):
                return False
            return not policy.max_sector_pct or (
                invested + value <= net_equity * fraction(policy.max_sector_pct)
            )

        low, high = 0, quantity
        while low < high:
            middle = (low + high + 1) // 2
            if fits(middle):
                low = middle
            else:
                high = middle - 1
        return low, reason if low < quantity or low < requested else ""
