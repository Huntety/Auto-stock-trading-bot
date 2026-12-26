from bisect import bisect_left
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta

from trading_system.data.types import DataError, kr_symbol
from trading_system.domain.market import Market, TradingStatus
from trading_system.domain.universe import (
    Listing,
    SecurityType,
    Turnover,
    UniversePolicy,
    UniverseReason,
    UniverseRow,
    UniverseSnapshot,
)

type StockKey = tuple[Market, str]

BLOCKED = {
    TradingStatus.WATCHLIST: UniverseReason.WATCHLIST,
    TradingStatus.SUSPENDED: UniverseReason.SUSPENDED,
    TradingStatus.LIQUIDATION: UniverseReason.LIQUIDATION,
    TradingStatus.DELISTED: UniverseReason.DELISTED,
}


@dataclass(frozen=True, slots=True)
class MonthlyInputs:
    cutoff: date
    sessions: Sequence[date]
    listings: Sequence[Listing]
    turnover: Sequence[Turnover]
    source: str
    incomplete: bool = False


def previous_month(month: date) -> date:
    return (month.replace(day=1) - timedelta(days=1)).replace(day=1)


def twice_median(values: Sequence[int]) -> int:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return 2 * ordered[middle]
    return ordered[middle - 1] + ordered[middle]


class MonthlyUniverse:
    def __init__(self, policy: UniversePolicy) -> None:
        self.policy = policy

    def build(
        self, month: date, inputs: MonthlyInputs, *, allow_unverified: bool = False
    ) -> UniverseSnapshot:
        if month.day != 1 or not previous_month(month) <= inputs.cutoff < month:
            raise DataError("기준일은 적용월 직전 달의 마지막 거래일이어야 합니다.")
        sessions = sorted({day for day in inputs.sessions if day < month})
        required = max(self.policy.window, self.policy.minimum_listing_sessions)
        if len(sessions) < required or sessions[-1] != inputs.cutoff:
            raise DataError(f"기준일까지의 공통 거래일이 최소 {required}개 필요합니다.")
        window = sessions[-self.policy.window :]
        known_days = set(window)
        listings: dict[StockKey, Listing] = {}
        for stock in inputs.listings:
            if stock.listed_at > inputs.cutoff:
                continue
            key = (stock.market, kr_symbol(stock.symbol))
            if key in listings:
                raise DataError(f"{key[0]} {key[1]} 기준정보가 중복되었습니다.")
            listings[key] = stock

        values: dict[StockKey, dict[date, int | None]] = {}
        for item in inputs.turnover:
            if item.session not in known_days:
                continue
            key = (item.market, kr_symbol(item.symbol))
            history = values.setdefault(key, {})
            if item.session in history:
                raise DataError(f"{key[0]} {key[1]} {item.session} 거래대금이 중복되었습니다.")
            if item.won is not None and (type(item.won) is not int or item.won < 0):
                raise DataError("거래대금은 원 단위의 음이 아닌 정수여야 합니다.")
            history[item.session] = item.won
        for market in Market:
            covered = {
                day
                for (value_market, _), history in values.items()
                if value_market is market
                for day in history
            }
            if not known_days <= covered or not any(key[0] is market for key in listings):
                raise DataError(
                    f"{market.value} 시장의 거래대금 또는 기준정보 파일이 누락되었습니다."
                )

        candidate: dict[Market, list[UniverseRow]] = {market: [] for market in Market}
        rejected: list[UniverseRow] = []
        unverified = inputs.incomplete
        for key, stock in listings.items():
            days = len(sessions) - bisect_left(sessions, stock.listed_at)
            history = values.get(key, {})
            row = UniverseRow(
                key[0],
                key[1],
                stock.name,
                UniverseReason.SELECTED,
                listing_sessions=days,
                status=stock.status,
            )
            problem = self._problem(stock, days, history, window)
            if problem is None and stock.status is TradingStatus.UNKNOWN:
                unverified = True
                if not allow_unverified:
                    problem = UniverseReason.STATUS_UNVERIFIED
            if problem is not None:
                rejected.append(replace(row, reason=problem))
            else:
                med = twice_median([value for day in window if (value := history[day]) is not None])
                candidate[stock.market].append(replace(row, twice_median_won=med))

        for (market, symbol), history in values.items():
            if (market, symbol) not in listings and inputs.cutoff in history:
                rejected.append(UniverseRow(market, symbol, "", UniverseReason.MISSING_LISTING))

        ranked: list[UniverseRow] = []
        for market, rows in candidate.items():
            rows.sort(key=lambda row: (-(row.twice_median_won or 0), row.symbol))
            ranked.extend(
                replace(
                    row,
                    rank=rank,
                    reason=(
                        UniverseReason.SELECTED
                        if rank <= self.policy.limit(market)
                        else UniverseReason.CUTOFF
                    ),
                )
                for rank, row in enumerate(rows, 1)
            )

        return UniverseSnapshot(
            month,
            inputs.cutoff,
            window[0],
            inputs.source,
            unverified,
            self.policy,
            tuple(ranked + sorted(rejected, key=lambda row: (row.market.value, row.symbol))),
        )

    def _problem(
        self,
        stock: Listing,
        days: int,
        history: Mapping[date, int | None],
        window: Sequence[date],
    ) -> UniverseReason | None:
        if stock.security is not SecurityType.COMMON:
            return UniverseReason.SECURITY
        if stock.status in BLOCKED:
            return BLOCKED[stock.status]
        if days < self.policy.minimum_listing_sessions:
            return UniverseReason.RECENT_LISTING
        if any(history.get(day) is None for day in window):
            return UniverseReason.INCOMPLETE_WINDOW
        if history[window[-1]] == 0:
            return UniverseReason.NO_TURNOVER
        return None
