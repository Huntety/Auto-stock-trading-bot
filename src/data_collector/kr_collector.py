"""
한국 주식(KOSPI/KOSDAQ) 시세 수집기.

FinanceDataReader를 사용합니다. pykrx보다 설치/사용이 단순하고
일봉 데이터 수집에는 충분히 안정적입니다. (분봉 등 더 세밀한 데이터가
필요해지면 이 파일만 pykrx 기반으로 교체하면 되고, 나머지 코드는
BaseDataCollector 인터페이스 덕분에 영향받지 않습니다.)
"""
from __future__ import annotations

from typing import Optional

import pandas as pd

from src.data_collector.base_collector import BaseDataCollector


class KRDataCollector(BaseDataCollector):
    """한국 주식 시세 수집기. ticker는 6자리 종목코드 문자열입니다 (예: "005930")."""

    def fetch(
        self,
        ticker: str,
        start_date: str,
        end_date: Optional[str] = None,
        interval: str = "1d",
    ) -> pd.DataFrame:
        if interval != "1d":
            raise NotImplementedError(
                "FinanceDataReader 기반 KRDataCollector는 일봉(1d)만 지원합니다. "
                "분봉이 필요하면 pykrx 또는 증권사 API 기반 수집기를 별도로 구현하세요."
            )

        # 지연 임포트: 이 라이브러리가 없어도 다른 수집기(US 등)는 동작하도록
        try:
            import FinanceDataReader as fdr
        except ImportError as e:
            raise ImportError(
                "FinanceDataReader가 설치되어 있지 않습니다. "
                "'pip install finance-datareader' 로 설치하세요."
            ) from e

        raw = fdr.DataReader(ticker, start_date, end_date)

        if raw.empty:
            raise ValueError(
                f"'{ticker}' 종목에 대해 {start_date}~{end_date or '오늘'} "
                f"기간 동안 데이터를 가져오지 못했습니다. 종목코드를 확인하세요."
            )

        df = self._normalize(raw)
        return df

    @staticmethod
    def _normalize(raw: pd.DataFrame) -> pd.DataFrame:
        """FinanceDataReader의 컬럼명(Open/High/Low/Close/Volume)을
        BaseDataCollector가 요구하는 소문자 스키마로 변환합니다.
        """
        rename_map = {
            "Open": "open",
            "High": "high",
            "Low": "low",
            "Close": "close",
            "Volume": "volume",
        }
        df = raw.rename(columns=rename_map)
        df = df[["open", "high", "low", "close", "volume"]].copy()

        df.index = pd.to_datetime(df.index)
        df.index.name = "date"

        # 결측치(휴장일 근처 등)는 전일 값으로 보정
        df = df.ffill().dropna()

        return df.sort_index()
