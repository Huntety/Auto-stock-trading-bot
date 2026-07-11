"""
horizon_days(예측 기간)를 여러 값으로 바꿔가며 분류 AUC/회귀 상관계수를
비교하는 실험 스크립트.

기술적 지표는 보통 하루보다 며칠~몇 주 뒤 방향에서 신호가 더 잘 나오는
경향이 있어서, 어떤 horizon이 가장 유리한지 빠르게 스캔합니다.
원본 시세/피처는 한 번만 계산하고(캐시 재사용), horizon마다 타겟
라벨링(TargetLabeler)만 다시 해서 반복 비용을 최소화했습니다.

사용법:
    python scripts/horizon_experiment.py
    python scripts/horizon_experiment.py --horizons 1,3,5,10,20
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd

from src.data_collector import get_collector
from src.features import TechnicalFeatureEngineer, TargetLabeler
from src.models import get_classifier, get_regressor, WalkForwardSplitter, evaluation
from src.utils.config_loader import Config
from src.utils.logger import get_logger

logger = get_logger("horizon_experiment")


def evaluate_horizon(
    raw_feat_df: pd.DataFrame, feature_columns: list[str], horizon_days: int
) -> dict:
    """주어진 horizon_days로 타겟을 다시 만들고, 워크포워드 평균 AUC/상관계수를 계산합니다."""
    labeler = TargetLabeler(horizon_days=horizon_days)
    df = labeler.transform(raw_feat_df)

    splitter = WalkForwardSplitter()
    splits = splitter.split(df)

    aucs, correlations, accuracies = [], [], []

    for split in splits:
        train_df = df.loc[df.index.intersection(split.train_index)]
        test_df = df.loc[df.index.intersection(split.test_index)]
        if train_df.empty or test_df.empty:
            continue

        clf = get_classifier()
        reg = get_regressor()
        clf.fit(train_df[feature_columns], train_df["target_class"])
        reg.fit(train_df[feature_columns], train_df["target_return"])

        proba = clf.predict_proba(test_df[feature_columns])
        pred_return = reg.predict(test_df[feature_columns])

        clf_eval = evaluation.classifier_metrics(test_df["target_class"], proba)
        reg_eval = evaluation.regressor_metrics(test_df["target_return"], pred_return)

        aucs.append(clf_eval["auc"])
        correlations.append(reg_eval["correlation"])
        accuracies.append(clf_eval["accuracy"])

    return {
        "horizon_days": horizon_days,
        "avg_auc": sum(aucs) / len(aucs) if aucs else float("nan"),
        "avg_accuracy": sum(accuracies) / len(accuracies) if accuracies else float("nan"),
        "avg_correlation": sum(correlations) / len(correlations) if correlations else float("nan"),
        "n_folds": len(aucs),
    }


def run_experiment(tickers: list[str], horizons: list[int]) -> None:
    cfg = Config()
    collector = get_collector()
    fe = TechnicalFeatureEngineer()

    # 원본 데이터+피처는 종목별로 한 번만 계산 (horizon 루프 밖)
    feat_dfs = {}
    feature_columns = None
    for ticker in tickers:
        raw_df = collector.fetch_with_cache(
            ticker,
            start_date=cfg.get("data.start_date"),
            end_date=cfg.get("data.end_date"),
            interval=cfg.get("data.interval", "1d"),
            force_refresh=False,
        )
        feat_df = fe.transform(raw_df)
        feat_dfs[ticker] = feat_df
        feature_columns = fe.feature_names_
        logger.info(f"{ticker} 피처 계산 완료 ({len(feat_df)}행)")

    results = []
    for horizon in horizons:
        logger.info(f"\n===== horizon_days={horizon} 평가 중 =====")
        per_ticker_results = []
        for ticker, feat_df in feat_dfs.items():
            r = evaluate_horizon(feat_df, feature_columns, horizon)
            r["ticker"] = ticker
            per_ticker_results.append(r)
            logger.info(
                f"  {ticker}: AUC={r['avg_auc']:.4f}, accuracy={r['avg_accuracy']:.4f}, "
                f"correlation={r['avg_correlation']:.4f} ({r['n_folds']} folds)"
            )

        avg_auc = sum(r["avg_auc"] for r in per_ticker_results) / len(per_ticker_results)
        avg_corr = sum(r["avg_correlation"] for r in per_ticker_results) / len(per_ticker_results)
        results.append({"horizon_days": horizon, "avg_auc": avg_auc, "avg_correlation": avg_corr})

    logger.info("\n===== horizon_days별 비교 요약 =====")
    logger.info(f"{'horizon_days':>12} | {'avg_auc':>8} | {'avg_correlation':>15}")
    for r in results:
        logger.info(f"{r['horizon_days']:>12} | {r['avg_auc']:>8.4f} | {r['avg_correlation']:>15.4f}")

    best = max(results, key=lambda r: r["avg_auc"])
    logger.info(
        f"\n가장 AUC가 높은 horizon_days: {best['horizon_days']} (AUC={best['avg_auc']:.4f}). "
        f"config.yaml의 features.target.horizon_days를 이 값으로 바꾸고 다시 백테스트해보세요."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--horizons", type=str, default="1,3,5,10,20",
        help="쉼표로 구분한 horizon_days 목록 (예: 1,3,5,10,20)",
    )
    args = parser.parse_args()
    horizons = [int(h.strip()) for h in args.horizons.split(",")]

    cfg = Config()
    tickers = cfg.get(f"market.tickers.{cfg.get('market.target')}", [])
    run_experiment(tickers, horizons)
