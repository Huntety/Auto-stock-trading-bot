"""
봉인 구간(held-out) 최종 검증.

지금까지 워크포워드 10-fold 결과를 반복해서 보며 하이퍼파라미터/피처/
랭킹기준을 튜닝해왔습니다. 이 과정에서 fold 10(가장 최근 구간)의 집계
결과도 여러 번 봤기 때문에, 엄밀히는 완전히 순수한 미지 구간이 아닙니다.

이 스크립트는 최근 lockbox_days(기본 60일)를 아예 학습에서 제외하고,
그 이전 데이터로만 모델을 새로 학습한 뒤, 봉인 구간에 대해 "정말 딱 한 번만"
평가합니다. 이 결과를 보고 하이퍼파라미터를 또 바꾸면 검증의 의미가
없어지므로, 여기서 나온 숫자는 참고만 하고 추가 튜닝의 근거로 쓰지
않는 것을 권장합니다.

사용법:
    python scripts/holdout_validation.py
    python scripts/holdout_validation.py --lockbox-days 90
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd

from src.backtest import BacktestEngine, RankingBacktestEngine, Portfolio, metrics
from src.data_collector import get_collector
from src.features import TechnicalFeatureEngineer, TargetLabeler, RelativeStrengthEngineer
from src.models import get_classifier, get_regressor, evaluation
from src.utils.config_loader import Config
from src.utils.logger import get_logger

logger = get_logger("holdout_validation")


def run_holdout_validation(lockbox_days: int) -> None:
    cfg = Config()
    tickers = cfg.get(f"market.tickers.{cfg.get('market.target')}", [])
    full_end_date = cfg.get("data.end_date")
    if not full_end_date:
        raise ValueError(
            "data.end_date가 config.yaml에 고정되어 있지 않습니다. "
            "봉인 구간 검증은 재현 가능한 고정 날짜가 필요합니다."
        )

    lockbox_start = (
        pd.Timestamp(full_end_date) - pd.Timedelta(days=lockbox_days)
    ).strftime("%Y-%m-%d")

    logger.info(
        f"\n===== 봉인 구간 검증 =====\n"
        f"  전체 데이터: {cfg.get('data.start_date')} ~ {full_end_date}\n"
        f"  학습 구간(봉인 구간 제외): {cfg.get('data.start_date')} ~ {lockbox_start}\n"
        f"  봉인(평가 전용) 구간: {lockbox_start} ~ {full_end_date} ({lockbox_days}일)\n"
        f"  ※ 이 결과를 보고 하이퍼파라미터를 또 조정하면 검증 의미가 없어집니다.\n"
    )

    # 1) 전체 데이터를 받아온 뒤, 학습 구간과 봉인 구간으로 직접 분리
    #    (fetch_with_cache는 이미 캐시된 전체 데이터를 그대로 씀 - 추가 API 호출 없음)
    collector = get_collector()
    fe = TechnicalFeatureEngineer()

    feat_dfs = {}
    for ticker in tickers:
        raw_df = collector.fetch_with_cache(
            ticker,
            start_date=cfg.get("data.start_date"),
            end_date=full_end_date,
            interval=cfg.get("data.interval", "1d"),
            force_refresh=False,
        )
        feat_dfs[ticker] = fe.transform(raw_df)

    rs_engineer = RelativeStrengthEngineer()
    feat_dfs = rs_engineer.transform(feat_dfs)
    feature_columns = fe.feature_names_ + rs_engineer.feature_names_

    labeler = TargetLabeler()
    datasets = {ticker: labeler.transform(df) for ticker, df in feat_dfs.items()}

    # 2) 학습 구간 / 봉인 구간으로 분리 (시간순, 절대 섞이지 않게)
    train_frames_X, train_frames_y_class, train_frames_y_return = [], [], []
    holdout_data = {}
    for ticker, df in datasets.items():
        train_part = df.loc[df.index < lockbox_start]
        holdout_part = df.loc[df.index >= lockbox_start]

        if not train_part.empty:
            train_frames_X.append(train_part[feature_columns])
            train_frames_y_class.append(train_part["target_class"])
            train_frames_y_return.append(train_part["target_return"])
        if not holdout_part.empty:
            holdout_data[ticker] = holdout_part

    X_train = pd.concat(train_frames_X)
    y_train_class = pd.concat(train_frames_y_class)
    y_train_return = pd.concat(train_frames_y_return)

    # 3) 학습 구간으로만 모델 학습 (봉인 구간은 절대 학습에 안 들어감)
    clf = get_classifier()
    reg = get_regressor()
    clf.fit(X_train, y_train_class)
    reg.fit(X_train, y_train_return)

    # 4) 봉인 구간에 대해 예측 정확도 평가
    holdout_X = pd.concat([df[feature_columns] for df in holdout_data.values()])
    holdout_y_class = pd.concat([df["target_class"] for df in holdout_data.values()])
    holdout_y_return = pd.concat([df["target_return"] for df in holdout_data.values()])

    clf_proba = clf.predict_proba(holdout_X)
    reg_pred = reg.predict(holdout_X)
    clf_eval = evaluation.classifier_metrics(holdout_y_class, clf_proba)
    reg_eval = evaluation.regressor_metrics(holdout_y_return, reg_pred)
    logger.info(evaluation.format_report("HOLDOUT", clf_eval, reg_eval))

    # 5) 봉인 구간에 대해 재무성과(전략 시뮬레이션)도 평가
    engine_cls = RankingBacktestEngine if cfg.get("strategy.type") == "ranking" else BacktestEngine
    engine = engine_cls(classifier=clf, regressor=reg, feature_columns=feature_columns)
    portfolio = engine.run(holdout_data)
    fin_result = metrics.summary(portfolio.equity_curve())

    logger.info(f"\n===== 봉인 구간 최종 결과 (참고만 하고 추가 튜닝 금지) =====")
    logger.info(f"분류 AUC: {clf_eval['auc']:.3f}, 회귀 상관계수: {reg_eval['correlation']:.3f}")
    logger.info(f"재무성과: {fin_result}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--lockbox-days", type=int, default=60,
        help="봉인(평가 전용) 구간 길이(일). 이 기간은 학습에서 완전히 제외됩니다.",
    )
    args = parser.parse_args()
    run_holdout_validation(args.lockbox_days)
