from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from trading_system.domain.market import Market, TradingStatus


class SecurityType(StrEnum):
    COMMON = "보통주"
    PREFERRED = "우선주"
    SPAC = "스팩"
    ETF = "ETF"
    ETN = "ETN"
    OTHER = "기타"


@dataclass(frozen=True, slots=True)
class UniversePolicy:
    kospi_limit: int = 200
    kosdaq_limit: int = 100
    window: int = 20
    minimum_listing_sessions: int = 120

    def limit(self, market: Market) -> int:
        return self.kospi_limit if market is Market.KOSPI else self.kosdaq_limit


@dataclass(frozen=True, slots=True)
class Listing:
    market: Market
    symbol: str
    name: str
    listed_at: date
    security: SecurityType
    status: TradingStatus = TradingStatus.UNKNOWN


@dataclass(frozen=True, slots=True)
class Turnover:
    market: Market
    symbol: str
    session: date
    won: int | None


class UniverseReason(StrEnum):
    SELECTED = "시장별 거래대금 중앙값 상위"
    CUTOFF = "시장별 정원 초과"
    SECURITY = "보통주 대상 아님"
    RECENT_LISTING = "상장 거래일 기준 미달"
    WATCHLIST = "관리종목"
    SUSPENDED = "거래정지"
    LIQUIDATION = "정리매매"
    DELISTED = "상장폐지"
    STATUS_UNVERIFIED = "기준일 거래 상태 미확인"
    INCOMPLETE_WINDOW = "최근 거래대금 관측 기간 부족"
    NO_TURNOVER = "기준일 거래대금 0원"
    MISSING_LISTING = "기준일 종목 기준정보 없음"


@dataclass(frozen=True, slots=True)
class UniverseRow:
    market: Market
    symbol: str
    name: str
    reason: UniverseReason
    rank: int | None = None
    twice_median_won: int | None = None
    listing_sessions: int | None = None
    status: TradingStatus = TradingStatus.UNKNOWN

    @property
    def included(self) -> bool:
        return self.reason is UniverseReason.SELECTED


@dataclass(frozen=True, slots=True)
class UniverseSnapshot:
    month: date
    cutoff: date
    window_start: date
    source: str
    preliminary: bool
    policy: UniversePolicy
    rows: tuple[UniverseRow, ...]
