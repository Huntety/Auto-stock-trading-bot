from dataclasses import asdict, dataclass
from datetime import date, timedelta
from math import sin
from pathlib import Path

import yaml

from trading_system.application.demo_jobs import BacktestInputs
from trading_system.domain.market import Market
from trading_system.domain.trading import Action, RunMode
from trading_system.infrastructure.settings import Settings, load_settings

DEMO_DATE = date(2026, 6, 12)
STARTING_VALUE = 100_000_000


@dataclass(frozen=True, slots=True)
class SampleStock:
    symbol: str
    name: str
    market: Market
    industry: str
    close: int
    median_turnover: int
    flow: int
    rank_score: float
    expected_return: tuple[float, float, float]
    signal: Action
    reason: str
    membership: str = "유지"


@dataclass(frozen=True, slots=True)
class SampleHolding:
    stock: SampleStock
    quantity: int
    cost: int

    @property
    def market_value(self) -> int:
        return self.quantity * self.stock.close

    @property
    def profit_rate(self) -> float:
        return self.stock.close / self.cost - 1


@dataclass(frozen=True, slots=True)
class SampleOrder:
    session: date
    name: str
    side: str
    quantity: int
    price: int
    status: str


@dataclass(frozen=True, slots=True)
class CurvePoint:
    session: date
    equity: float
    kospi: float
    kosdaq: float
    drawdown: float


@dataclass(frozen=True, slots=True)
class SampleBacktest:
    points: tuple[CurvePoint, ...]
    total_return: float
    max_drawdown: float
    costs: int
    trades: int
    drawdown_by_month: dict[str, float]
    monthly_returns: dict[str, float]


@dataclass(frozen=True, slots=True)
class FeaturePoint:
    session: date
    momentum: float
    relative_volume: float
    volatility: float


class DemoDashboard:
    """Provides deterministic screen data and reads the project's settings."""

    def __init__(self, config_path: Path) -> None:
        self.config_path = config_path
        self._stocks = (
            SampleStock(
                "M001",
                "한빛반도체",
                Market.KOSPI,
                "반도체",
                82_600,
                57_300_000_000,
                840_000_000,
                0.84,
                (0.012, 0.028, 0.035),
                Action.BUY,
                "모멘텀과 유동성 기준 충족",
            ),
            SampleStock(
                "M002",
                "새움모빌리티",
                Market.KOSPI,
                "운송장비",
                61_500,
                42_100_000_000,
                230_000_000,
                0.68,
                (0.006, 0.015, 0.023),
                Action.HOLD,
                "보유 기준 충족",
            ),
            SampleStock(
                "M003",
                "이든바이오",
                Market.KOSDAQ,
                "헬스케어",
                49_800,
                32_400_000_000,
                -90_000_000,
                0.77,
                (0.009, 0.022, 0.028),
                Action.BUY,
                "예상 수익률 기준 충족",
                "신규 편입",
            ),
            SampleStock(
                "M004",
                "다온소프트",
                Market.KOSDAQ,
                "소프트웨어",
                32_400,
                15_900_000_000,
                -120_000_000,
                0.46,
                (-0.003, 0.002, 0.004),
                Action.HOLD,
                "변동성 기준 관찰",
            ),
            SampleStock(
                "M005",
                "해솔에너지",
                Market.KOSPI,
                "에너지",
                28_900,
                12_700_000_000,
                -210_000_000,
                0.33,
                (-0.006, -0.013, -0.010),
                Action.SELL,
                "상대강도 기준 하락",
            ),
            SampleStock(
                "M006",
                "온유로보틱스",
                Market.KOSDAQ,
                "기계",
                17_700,
                2_400_000_000,
                -32_000_000,
                0.19,
                (-0.009, -0.017, -0.024),
                Action.HOLD,
                "거래대금 하한 미달",
                "제외",
            ),
        )

    def settings(self) -> Settings:
        return load_settings(self.config_path)

    @staticmethod
    def preview_settings(settings: Settings, mode: RunMode, minimum: int, maximum: int) -> str:
        if minimum < 1 or minimum > maximum:
            raise ValueError("최소 보유 기간은 1일 이상이며 최대 보유 기간 이하여야 합니다.")
        return yaml.safe_dump(
            {
                "mode": mode.value,
                "storage": {"root": str(settings.data_root)},
                "universe": asdict(settings.universe),
                "models": asdict(settings.models),
                "paper": asdict(settings.paper),
                "backtest": {
                    **asdict(settings.backtest),
                    "allocation": settings.backtest.allocation.value,
                },
                "strategy": {
                    "horizons": list(settings.strategy.horizons),
                    "min_holding_days": minimum,
                    "max_holding_days": maximum,
                },
            },
            allow_unicode=True,
            sort_keys=False,
        )

    def universe(self, market: Market | None = None) -> tuple[SampleStock, ...]:
        return tuple(stock for stock in self._stocks if market is None or stock.market == market)

    def predictions(self, market: Market | None = None) -> tuple[SampleStock, ...]:
        eligible = (stock for stock in self.universe(market) if stock.membership != "제외")
        return tuple(sorted(eligible, key=lambda stock: stock.rank_score, reverse=True))

    def holdings(self) -> tuple[SampleHolding, ...]:
        return (
            SampleHolding(self._stocks[0], 340, 78_950),
            SampleHolding(self._stocks[1], 380, 59_320),
            SampleHolding(self._stocks[3], 590, 33_100),
        )

    def orders(self) -> tuple[SampleOrder, ...]:
        stocks = self._stocks
        return (
            SampleOrder(DEMO_DATE, stocks[0].name, "매수", 100, 81_700, "체결"),
            SampleOrder(DEMO_DATE, stocks[4].name, "매도", 80, 29_050, "체결"),
            SampleOrder(DEMO_DATE, stocks[2].name, "매수", 60, 49_200, "미체결"),
            SampleOrder(DEMO_DATE - timedelta(days=1), stocks[3].name, "매수", 200, 32_900, "체결"),
        )

    @staticmethod
    def _sessions(count: int) -> tuple[date, ...]:
        # The demo uses weekdays as chart labels. Market calendars are a data-phase feature.
        days: list[date] = []
        session = DEMO_DATE
        while len(days) < count:
            if session.weekday() < 5:
                days.append(session)
            session -= timedelta(days=1)
        return tuple(reversed(days))

    def curve(
        self,
        length: int = 65,
        capital: int = STARTING_VALUE,
        *,
        multiplier: float = 1.0,
        costs: int = 0,
    ) -> tuple[CurvePoint, ...]:
        sessions = self._sessions(65)[-length:]
        points = []
        peak = float(capital)
        offset = 65 - len(sessions)

        def portfolio_path(step: int) -> float:
            return step * 0.00118 + sin(step * 0.28) * 0.007 + sin(step * 1.63) * 0.0053

        for index, session in enumerate(sessions):
            step = offset + index
            drift = portfolio_path(step) - portfolio_path(offset)
            equity = capital * (1 + multiplier * drift) - costs * index / max(1, length - 1)
            peak = max(peak, equity)
            points.append(
                CurvePoint(
                    session=session,
                    equity=round(equity, 2),
                    kospi=1 + index * 0.00057 + sin(index * 0.34) * 0.007,
                    kosdaq=1 + index * 0.00035 + sin(index * 0.48) * 0.010,
                    drawdown=equity / peak - 1,
                )
            )
        return tuple(points)

    def features(self, stock: SampleStock) -> tuple[FeaturePoint, ...]:
        factor = int(stock.symbol[-1])
        return tuple(
            FeaturePoint(
                session=session,
                momentum=sin(index * 0.35 + factor) * 0.020 + index * 0.001,
                relative_volume=0.98 + sin(index * 0.79 + factor) * 0.34 + index * 0.013,
                volatility=0.012 + (sin(index * 0.6 + factor) + 1) * 0.006,
            )
            for index, session in enumerate(self._sessions(35))
        )

    def backtest(self, inputs: BacktestInputs) -> SampleBacktest:
        sample_fills = {20: 8, 40: 17, 65: 27}[inputs.sessions]
        turnover_fraction = sample_fills * 0.08
        costs = round(inputs.initial_cash * turnover_fraction * inputs.commission_bps / 10_000)
        multiplier = 1.0 if inputs.strategy == "모멘텀" else 0.68
        points = self.curve(
            inputs.sessions, inputs.initial_cash, multiplier=multiplier, costs=costs
        )
        monthly_returns: dict[str, float] = {}
        drawdowns: dict[str, float] = {}
        monthly_base = float(inputs.initial_cash)
        month = f"{points[0].session:%Y-%m}"
        for index, point in enumerate(points):
            point_month = f"{point.session:%Y-%m}"
            if point_month != month:
                month = point_month
                monthly_base = points[index - 1].equity
            monthly_returns[month] = point.equity / monthly_base - 1
            drawdowns[month] = min(drawdowns.get(month, 0.0), point.drawdown)
        return SampleBacktest(
            points=points,
            total_return=points[-1].equity / inputs.initial_cash - 1,
            max_drawdown=min(point.drawdown for point in points),
            costs=costs,
            trades=sample_fills,
            drawdown_by_month=drawdowns,
            monthly_returns=monthly_returns,
        )
