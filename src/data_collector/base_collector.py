"""
모든 데이터 수집기가 상속받는 추상 베이스 클래스.

이 인터페이스만 지키면 한국/미국/암호화폐 등 어떤 시장의
수집기를 추가하더라도 피처 엔지니어링, 백테스팅, 모델 코드는
전혀 수정할 필요가 없습니다. (Liskov 치환 원칙)
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional

import pandas as pd

from src.utils.logger import get_logger


class BaseDataCollector(ABC):
    """시세 데이터 수집기의 공통 인터페이스.

    반환하는 DataFrame은 항상 아래 컬럼 스키마를 따라야 합니다:
        index: DatetimeIndex
        columns: ["open", "high", "low", "close", "volume"]
    이 스키마를 지켜야 features/backtest 계층이 시장에 상관없이 동작합니다.
    """

    REQUIRED_COLUMNS = ["open", "high", "low", "close", "volume"]

    def __init__(self, cache_dir: str = "data/"):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.logger = get_logger(self.__class__.__name__)

    @abstractmethod
    def fetch(
        self,
        ticker: str,
        start_date: str,
        end_date: Optional[str] = None,
        interval: str = "1d",
    ) -> pd.DataFrame:
        """외부 소스(API, 라이브러리)에서 시세 데이터를 가져옵니다.

        하위 클래스가 반드시 구현해야 하며, REQUIRED_COLUMNS 스키마로
        정규화된 DataFrame을 반환해야 합니다.
        """
        raise NotImplementedError

    def fetch_with_cache(
        self,
        ticker: str,
        start_date: str,
        end_date: Optional[str] = None,
        interval: str = "1d",
        force_refresh: bool = False,
    ) -> pd.DataFrame:
        """캐시를 우선 활용하되, 새로 받아온 데이터는 기존 캐시를 덮어쓰지 않고
        "병합"합니다. API 호출 횟수를 아끼기 위한 공통 로직이라 베이스
        클래스에 구현해두고, 하위 클래스는 fetch()만 구현하면 됩니다
        (템플릿 메서드 패턴).

        중요(실제 겪은 사고): 예전에는 새로 받은 데이터로 캐시 파일을 통째로
        덮어썼습니다. 그래서 백테스트(전체 히스토리 요청)로 캐시를 채워둔
        뒤, 모의투자 실행(최근 250일만 요청 + force_refresh=True)이 그
        캐시를 "최근 250일치"로 덮어써버려서, 다음 백테스트가 몇 년치가
        아니라 250일치 데이터만 갖고 도는 사고가 있었습니다. 이제는 새로
        받은 데이터를 기존 캐시와 합집합으로 병합해서 저장하므로, 어느
        쪽에서 어떤 기간을 요청하든 캐시는 계속 누적되기만 하고 줄어들지
        않습니다.
        """
        cache_path = self._cache_path(ticker, interval)
        cached_df = pd.read_parquet(cache_path) if cache_path.exists() else None

        if cached_df is not None and not force_refresh:
            requested_range_covered = (
                cached_df.index.min() <= pd.Timestamp(start_date)
                and (end_date is None or cached_df.index.max() >= pd.Timestamp(end_date))
            )
            if requested_range_covered:
                self.logger.info(f"캐시 사용: {cache_path}")
                return self._filter_date_range(cached_df, start_date, end_date)
            self.logger.info(
                f"캐시에 요청 범위가 일부 없어 갱신합니다: {cache_path} "
                f"(캐시 범위: {cached_df.index.min().date()}~{cached_df.index.max().date()})"
            )

        self.logger.info(f"데이터 수집 중: {ticker} ({start_date} ~ {end_date or '오늘'})")
        new_df = self.fetch(ticker, start_date, end_date, interval)
        self._validate_schema(new_df)

        if cached_df is not None:
            # 기존 캐시와 합집합으로 병합 (겹치는 날짜는 새로 받은 값 우선),
            # 절대 기존 캐시 범위를 축소시키지 않습니다.
            merged_df = pd.concat([cached_df, new_df])
            merged_df = merged_df[~merged_df.index.duplicated(keep="last")].sort_index()
        else:
            merged_df = new_df

        merged_df.to_parquet(cache_path)
        self.logger.info(
            f"캐시 저장 완료: {cache_path} (이번 요청 {len(new_df)}행, "
            f"캐시 전체 {len(merged_df)}행: {merged_df.index.min().date()}~{merged_df.index.max().date()})"
        )
        return self._filter_date_range(merged_df, start_date, end_date)

    def _cache_path(self, ticker: str, interval: str) -> Path:
        safe_ticker = ticker.replace("/", "_")
        return self.cache_dir / f"{safe_ticker}_{interval}.parquet"

    def _validate_schema(self, df: pd.DataFrame) -> None:
        missing = set(self.REQUIRED_COLUMNS) - set(df.columns)
        if missing:
            raise ValueError(
                f"{self.__class__.__name__}.fetch()가 필수 컬럼을 빠뜨렸습니다: {missing}"
            )
        if not isinstance(df.index, pd.DatetimeIndex):
            raise TypeError("인덱스는 반드시 DatetimeIndex여야 합니다.")

    @staticmethod
    def _filter_date_range(
        df: pd.DataFrame, start_date: str, end_date: Optional[str]
    ) -> pd.DataFrame:
        mask = df.index >= pd.Timestamp(start_date)
        if end_date:
            mask &= df.index <= pd.Timestamp(end_date)
        return df.loc[mask]
