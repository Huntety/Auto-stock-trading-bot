"""
미국 주식 시세 수집기 (Alpaca Market Data API).

시세 데이터와 매매(trading/alpaca_broker.py)를 같은 Alpaca 계정으로
통일해서 사용합니다. API 키는 .env 파일의 ALPACA_API_KEY / ALPACA_SECRET_KEY
에서 읽어옵니다 (Config.env() 참고).

주의: 시세 데이터 조회는 모의투자(paper)/실전 계정 구분 없이 동일한
market data API를 사용합니다 (Alpaca 정책). paper/live 구분은 주문
실행(trading 계층)에서만 의미를 가집니다.
"""
from __future__ import annotations

from typing import Optional

import pandas as pd

from src.data_collector.base_collector import BaseDataCollector
from src.utils.config_loader import Config


class USDataCollector(BaseDataCollector):
    """미국 주식 시세 수집기. ticker는 심볼 문자열입니다 (예: "AAPL")."""

    # config.yaml의 interval 표기 -> alpaca-py TimeFrame 매핑
    _INTERVAL_MAP = {
        "1d": ("Day", 1),
        "1h": ("Hour", 1),
        "5m": ("Minute", 5),
        "1m": ("Minute", 1),
    }

    def __init__(self, cache_dir: str = "data/"):
        super().__init__(cache_dir)
        self._client = None  # 지연 초기화 (API 키 없이도 클래스 임포트는 가능하게)

    def _get_client(self):
        if self._client is not None:
            return self._client

        try:
            from alpaca.data.historical import StockHistoricalDataClient
        except ImportError as e:
            raise ImportError(
                "alpaca-py가 설치되어 있지 않습니다. 'pip install alpaca-py' 로 설치하세요."
            ) from e

        api_key = Config.env("ALPACA_API_KEY")
        secret_key = Config.env("ALPACA_SECRET_KEY")
        if not api_key or not secret_key:
            raise RuntimeError(
                "ALPACA_API_KEY / ALPACA_SECRET_KEY가 .env에 설정되어 있지 않습니다. "
                ".env.example을 참고해서 .env 파일을 만드세요."
            )

        self._client = StockHistoricalDataClient(api_key, secret_key)
        return self._client

    def fetch(
        self,
        ticker: str,
        start_date: str,
        end_date: Optional[str] = None,
        interval: str = "1d",
    ) -> pd.DataFrame:
        if interval not in self._INTERVAL_MAP:
            raise ValueError(
                f"지원하지 않는 interval입니다: {interval}. "
                f"지원 목록: {list(self._INTERVAL_MAP.keys())}"
            )

        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.timeframe import TimeFrame, TimeFrameUnit

        unit_name, amount = self._INTERVAL_MAP[interval]
        timeframe = TimeFrame(amount, getattr(TimeFrameUnit, unit_name))

        client = self._get_client()

        request = StockBarsRequest(
            symbol_or_symbols=ticker,
            timeframe=timeframe,
            start=pd.Timestamp(start_date).to_pydatetime(),
            end=pd.Timestamp(end_date).to_pydatetime() if end_date else None,
        )

        bars = client.get_stock_bars(request)
        raw = bars.df  # MultiIndex (symbol, timestamp) DataFrame

        if raw.empty:
            raise ValueError(
                f"'{ticker}' 심볼에 대해 {start_date}~{end_date or '오늘'} "
                f"기간 동안 데이터를 가져오지 못했습니다. 심볼 또는 API 키를 확인하세요."
            )

        # 단일 심볼 요청이라도 alpaca-py는 (symbol, timestamp) MultiIndex를 반환하므로
        # symbol 레벨을 제거해서 단순 DatetimeIndex로 맞춥니다.
        if isinstance(raw.index, pd.MultiIndex):
            raw = raw.xs(ticker, level="symbol")

        df = self._normalize(raw)
        return df

    @staticmethod
    def _normalize(raw: pd.DataFrame) -> pd.DataFrame:
        """alpaca-py 컬럼명(open/high/low/close/volume은 이미 소문자)을
        정규화하고, timezone 정보를 제거해 BaseDataCollector 캐시(parquet)와
        호환되게 맞춥니다.
        """
        df = raw[["open", "high", "low", "close", "volume"]].copy()

        df.index = pd.to_datetime(df.index)
        if df.index.tz is not None:
            df.index = df.index.tz_convert("America/New_York").tz_localize(None)
        df.index.name = "date"

        df = df.ffill().dropna()
        return df.sort_index()
