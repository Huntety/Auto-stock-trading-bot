"""
기술적 지표 기반 피처 엔지니어링.

외부 지표 라이브러리(ta-lib 등)에 대한 의존을 피하고 pandas/numpy만으로
직접 계산합니다. ta-lib은 설치가 까다로운 경우가 많아서, 이 프로젝트
초기 단계에서는 순수 pandas 구현으로 의존성을 최소화했습니다.

config.yaml의 features.technical_indicators 리스트에 있는 지표만 계산합니다.
새 지표를 추가하려면:
  1) _INDICATOR_FUNCS 딕셔너리에 "지표이름": 계산함수 등록
  2) config.yaml의 technical_indicators 리스트에 이름 추가
"""
from __future__ import annotations

import pandas as pd

from src.features.base_feature import BaseFeatureEngineer
from src.utils.config_loader import Config


class TechnicalFeatureEngineer(BaseFeatureEngineer):
    """설정에 명시된 기술적 지표들을 계산해서 컬럼으로 추가합니다."""

    def __init__(self, indicators: list[str] | None = None):
        super().__init__()
        cfg = Config()
        self.indicators = indicators if indicators is not None else cfg.get("features.technical_indicators", [])

        self._INDICATOR_FUNCS = {
            "sma_5": lambda df: self._sma(df, 5),
            "sma_20": lambda df: self._sma(df, 20),
            "sma_60": lambda df: self._sma(df, 60),
            "rsi_14": lambda df: self._rsi(df, 14),
            "macd": self._macd,
            "bollinger_band": self._bollinger_band,
            "volume_change": self._volume_change,
            "volatility_regime": self._volatility_regime,
        }

    def transform(self, df: pd.DataFrame) -> pd.DataFrame:
        self._check_input_schema(df)
        result = df.copy()

        self.feature_names_ = []
        for name in self.indicators:
            if name not in self._INDICATOR_FUNCS:
                self.logger.warning(f"알 수 없는 지표라 건너뜁니다: {name}")
                continue

            new_cols = self._INDICATOR_FUNCS[name](result)
            for col_name, series in new_cols.items():
                result[col_name] = series
                self.feature_names_.append(col_name)

        # 지표 계산 초반 구간(예: SMA60은 앞 59개가 NaN)은 학습에 못 쓰므로 제거
        result = result.dropna(subset=self.feature_names_)

        self.logger.info(
            f"피처 생성 완료: {len(self.feature_names_)}개 컬럼, {len(result)} rows 남음"
        )
        return result

    # ---- 개별 지표 계산 함수들 (모두 {컬럼명: Series} 딕셔너리를 반환) ----

    @staticmethod
    def _sma(df: pd.DataFrame, window: int) -> dict[str, pd.Series]:
        return {f"sma_{window}": df["close"].rolling(window).mean()}

    @staticmethod
    def _rsi(df: pd.DataFrame, window: int) -> dict[str, pd.Series]:
        delta = df["close"].diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)

        avg_gain = gain.rolling(window).mean()
        avg_loss = loss.rolling(window).mean()

        # 0으로 나누기 방지: avg_loss가 0이면 RSI는 100에 가까워야 함
        rs = avg_gain / avg_loss.replace(0, 1e-10)
        rsi = 100 - (100 / (1 + rs))
        return {f"rsi_{window}": rsi}

    @staticmethod
    def _macd(df: pd.DataFrame) -> dict[str, pd.Series]:
        ema_12 = df["close"].ewm(span=12, adjust=False).mean()
        ema_26 = df["close"].ewm(span=26, adjust=False).mean()
        macd_line = ema_12 - ema_26
        signal_line = macd_line.ewm(span=9, adjust=False).mean()
        return {
            "macd_line": macd_line,
            "macd_signal": signal_line,
            "macd_histogram": macd_line - signal_line,
        }

    @staticmethod
    def _bollinger_band(df: pd.DataFrame, window: int = 20, n_std: float = 2.0) -> dict[str, pd.Series]:
        sma = df["close"].rolling(window).mean()
        std = df["close"].rolling(window).std()
        upper = sma + n_std * std
        lower = sma - n_std * std
        # 절대 가격 대신 밴드 내 위치(0~1)로 정규화 -> 종목/시대 간 비교 가능하게
        band_position = (df["close"] - lower) / (upper - lower).replace(0, 1e-10)
        return {
            "bb_upper": upper,
            "bb_lower": lower,
            "bb_position": band_position,
        }

    @staticmethod
    def _volume_change(df: pd.DataFrame) -> dict[str, pd.Series]:
        return {"volume_change": df["volume"].pct_change()}

    @staticmethod
    def _volatility_regime(
        df: pd.DataFrame, short_window: int = 20, long_window: int = 120
    ) -> dict[str, pd.Series]:
        """단기 변동성 / 장기 평균 변동성 비율.

        1보다 크면 "지금이 평소보다 변동성이 큰 국면"이라는 뜻입니다.
        절대적인 변동성 수치보다, 이 비율이 종목/시대와 무관하게 "지금이
        상대적으로 조용한지 불안한지"를 알려줘서 모델이 국면을 구분하는 데
        도움이 될 수 있습니다 (예: 급락장에서는 기술적 지표 신뢰도가 떨어짐).
        """
        daily_returns = df["close"].pct_change()
        short_vol = daily_returns.rolling(short_window).std()
        long_vol = daily_returns.rolling(long_window).std()
        regime = short_vol / long_vol.replace(0, 1e-10)
        return {"volatility_regime": regime}
