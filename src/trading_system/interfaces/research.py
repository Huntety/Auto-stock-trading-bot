from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Protocol

from trading_system.domain.market import DailyBar, Market
from trading_system.domain.research import FeatureRow, ForwardLabel, RegimeEstimate, WalkForwardFold


class IFeatureExtractor(Protocol):
    def transform(self, bars: Sequence[DailyBar], *, as_of: datetime) -> Sequence[FeatureRow]: ...


class ILabelGenerator(Protocol):
    def generate(
        self,
        stock_bars: Sequence[DailyBar],
        benchmark_bars: Mapping[Market, Sequence[DailyBar]],
        universe: Mapping[date, Sequence[str]],
        *,
        horizons: Sequence[int],
    ) -> Sequence[ForwardLabel]: ...


class IMarketRegimeModel(Protocol):
    def predict(self, market: Market, features: Sequence[FeatureRow]) -> RegimeEstimate: ...


class IRankingModel(Protocol):
    def fit(self, features: Sequence[FeatureRow], labels: Sequence[ForwardLabel]) -> None: ...

    def score(self, features: Sequence[FeatureRow]) -> Sequence[float]: ...


class IReturnModel(Protocol):
    def fit(self, features: Sequence[FeatureRow], labels: Sequence[ForwardLabel]) -> None: ...

    def predict(self, features: Sequence[FeatureRow]) -> Sequence[Mapping[int, float]]: ...


class IValidator(Protocol):
    def split(
        self, sessions: Sequence[date], labels: Sequence[ForwardLabel]
    ) -> Sequence[WalkForwardFold]: ...
