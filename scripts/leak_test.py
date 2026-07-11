"""
파이프라인 자체가 정상 작동하는지 검증하는 진단 스크립트.

"실제 신호가 없어서 AUC가 0.5인가" vs "파이프라인 버그(인덱스 밀림 등)로
있는 신호도 못 찾고 있나"를 구분하기 위해, 일부러 미래 정보(정답)를 피처에
하나 끼워 넣고 돌려봅니다. 이러면 AUC가 거의 1.0에 가깝게 나와야 정상입니다
(안 나오면 파이프라인에 버그가 있다는 뜻).

사용법:
    python scripts/leak_test.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
import pandas as pd

from src.data_collector import get_collector
from src.features import TechnicalFeatureEngineer, TargetLabeler
from src.models import get_classifier, WalkForwardSplitter, evaluation
from src.utils.config_loader import Config
from src.utils.logger import get_logger

logger = get_logger("leak_test")


def build_dataset_with_cheat(ticker: str) -> tuple[pd.DataFrame, list[str], list[str]]:
    """정상 피처 + '치팅 피처'(정답에서 유도한 값)를 함께 만듭니다."""
    cfg = Config()
    collector = get_collector()

    raw_df = collector.fetch_with_cache(
        ticker,
        start_date=cfg.get("data.start_date"),
        end_date=cfg.get("data.end_date"),
        interval=cfg.get("data.interval", "1d"),
        force_refresh=False,  # 로컬에 캐시된 데이터가 있으면 그대로 재사용 (네트워크 불필요)
    )

    fe = TechnicalFeatureEngineer()
    feat_df = fe.transform(raw_df)

    labeler = TargetLabeler()
    final_df = labeler.transform(feat_df)

    # 치팅 피처: 정답(target_return)에 아주 약간의 노이즈만 섞은 값.
    # 노이즈를 조금 섞는 이유: 완전히 그대로 넣으면 상수 관계라 오히려
    # 일부 모델 구현에서 수치적으로 이상하게 동작할 수 있어, 현실적인
    # "거의 완벽한 신호"에 가깝게 만듭니다.
    rng = np.random.default_rng(42)
    noise = rng.normal(0, final_df["target_return"].std() * 0.05, size=len(final_df))
    final_df["cheat_signal"] = final_df["target_return"] + noise

    return final_df, fe.feature_names_, fe.feature_names_ + ["cheat_signal"]


def run_leak_test(ticker: str) -> None:
    final_df, real_feature_columns, cheat_feature_columns = build_dataset_with_cheat(ticker)

    splitter = WalkForwardSplitter()
    splits = splitter.split(final_df)
    split = splits[-1]  # 가장 최근 fold 하나만 빠르게 확인

    train_df = final_df.loc[final_df.index.intersection(split.train_index)]
    test_df = final_df.loc[final_df.index.intersection(split.test_index)]

    logger.info(f"검증 대상: {ticker}, train={len(train_df)}행, test={len(test_df)}행")

    # --- 케이스 A: 치팅 피처 포함 (AUC가 거의 1.0 나와야 정상) ---
    clf_cheat = get_classifier()
    clf_cheat.fit(train_df[cheat_feature_columns], train_df["target_class"])
    proba_cheat = clf_cheat.predict_proba(test_df[cheat_feature_columns])
    eval_cheat = evaluation.classifier_metrics(test_df["target_class"], proba_cheat)

    # --- 케이스 B: 실제 피처만 (지금 겪고 있는 결과와 비슷하게 나와야 정상) ---
    clf_real = get_classifier()
    clf_real.fit(train_df[real_feature_columns], train_df["target_class"])
    proba_real = clf_real.predict_proba(test_df[real_feature_columns])
    eval_real = evaluation.classifier_metrics(test_df["target_class"], proba_real)

    logger.info(f"\n[케이스 A: 치팅 피처 포함] AUC={eval_cheat['auc']:.4f}, accuracy={eval_cheat['accuracy']:.4f}")
    logger.info(f"[케이스 B: 실제 피처만]   AUC={eval_real['auc']:.4f}, accuracy={eval_real['accuracy']:.4f}")

    if eval_cheat["auc"] >= 0.9:
        logger.info(
            "\n✅ 파이프라인은 정상입니다 (치팅 피처로는 AUC가 높게 나옴). "
            "케이스 B가 0.5 근처인 건 파이프라인 버그가 아니라 "
            "실제 피처에 신호가 부족하다는 뜻입니다."
        )
    else:
        logger.warning(
            "\n⚠️ 치팅 피처를 넣었는데도 AUC가 낮습니다. 파이프라인 어딘가에 "
            "버그(타겟/피처 인덱스 밀림 등)가 있을 가능성이 높습니다. "
            "TargetLabeler의 shift 방향이나 WalkForwardSplitter의 인덱스 정렬을 재점검하세요."
        )


if __name__ == "__main__":
    cfg = Config()
    tickers = cfg.get(f"market.tickers.{cfg.get('market.target')}", [])
    run_leak_test(tickers[0])
