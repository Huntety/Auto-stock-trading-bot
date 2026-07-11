"""
종목 간 상대강도(cross-sectional relative strength) 계산.

TechnicalFeatureEngineer의 다른 지표들은 종목 하나만 보고 계산 가능하지만,
"이 종목이 오늘 다른 종목들 대비 얼마나 잘 나가는지"는 전체 종목을 동시에
놓고 비교해야만 계산할 수 있습니다. 그래서 이 클래스는 단일 DataFrame이
아니라 {종목: DataFrame} 딕셔너리 전체를 입력받습니다.

미래 정보 누출 방지: 각 날짜의 상대강도는 그 날짜까지의 과거
return_window일 수익률만 사용합니다. 미래 데이터는 전혀 사용하지 않습니다.
"""
from __future__ import annotations

import pandas as pd

from src.utils.config_loader import Config
from src.utils.logger import get_logger


class RelativeStrengthEngineer:
    """여러 종목의 피처 DataFrame을 받아 상대강도 컬럼을 추가합니다."""

    def __init__(self, return_window: int | None = None):
        cfg = Config()
        self.return_window = (
            return_window if return_window is not None else cfg.get("features.relative_strength.window", 20)
        )
        self.logger = get_logger(self.__class__.__name__)
        self.feature_names_ = ["relative_strength"]

    def transform(self, feat_dfs: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
        """각 종목 DataFrame에 relative_strength 컬럼을 추가해서 반환합니다.

        relative_strength = 이 종목의 최근 N일 수익률의, 같은 날짜 기준
        전체 종목 대비 백분위 순위(0~1). 0.9면 "오늘 상위 10% 안에 드는
        강한 종목", 0.1이면 "하위 10%인 약한 종목"이라는 뜻입니다.
        """
        if len(feat_dfs) < 2:
            self.logger.warning(
                "종목이 2개 미만이라 상대강도를 계산할 수 없습니다 (비교 대상 없음). "
                "relative_strength를 0.5(중립)로 채웁니다."
            )
            return {
                symbol: self._fill_neutral(df) for symbol, df in feat_dfs.items()
            }

        # 1) 종목별 N일 수익률을 하나의 넓은(wide) DataFrame으로 모음 (컬럼=종목, 행=날짜)
        returns_wide = pd.DataFrame(
            {symbol: df["close"].pct_change(self.return_window) for symbol, df in feat_dfs.items()}
        )

        # 2) 같은 날짜(행)끼리 비교해서 백분위 순위 계산 (0~1). axis=1 -> 행 방향(종목 간) 비교
        rank_wide = returns_wide.rank(axis=1, pct=True)

        # 3) 각 종목 DataFrame에 자신의 상대강도 컬럼만 붙여서 반환
        result = {}
        for symbol, df in feat_dfs.items():
            merged = df.copy()
            merged["relative_strength"] = rank_wide[symbol]
            result[symbol] = merged.dropna(subset=["relative_strength"])

        self.logger.info(
            f"상대강도 계산 완료: {len(feat_dfs)}개 종목, {self.return_window}일 수익률 기준"
        )
        return result

    def _fill_neutral(self, df: pd.DataFrame) -> pd.DataFrame:
        merged = df.copy()
        merged["relative_strength"] = 0.5
        return merged
