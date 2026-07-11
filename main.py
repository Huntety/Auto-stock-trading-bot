"""
프로젝트 진입점 — 데이터수집 -> 피처생성 -> 학습(워크포워드) -> 백테스트 -> (선택)모의투자 실행

사용법:
    python main.py --mode backtest     # 워크포워드 백테스트만 실행
    python main.py --mode paper        # 백테스트 후 모의투자 루프 시작

실행 전 준비:
    1) pip install -r requirements.txt
    2) .env.example을 .env로 복사하고 Alpaca API 키 입력
"""
from __future__ import annotations

import argparse
from datetime import datetime

import pandas as pd

from src.backtest import BacktestEngine, RankingBacktestEngine, Portfolio, metrics
from src.data_collector import get_collector
from src.features import TechnicalFeatureEngineer, TargetLabeler, RelativeStrengthEngineer
from src.models import get_classifier, get_regressor, WalkForwardSplitter
from src.models import evaluation
from src.trading import TradingExecutor, get_broker
from src.utils.config_loader import Config
from src.utils.logger import get_logger

logger = get_logger("main")


def log_effective_config() -> None:
    """실행에 실제로 적용되는 핵심 설정값을 한눈에 보여줍니다.

    config.yaml을 수정하고 저장을 깜빡하거나, 다른 경로의 파일을 고쳐서
    의도와 다른 값으로 돌아가는 걸 뒤늦게(결과가 이상해서야) 알아채는
    사고가 실제로 여러 번 있었습니다. 매 실행 시작 시 이 로그를 먼저
    찍어서, 잘못된 설정으로 몇 분씩 학습/백테스트를 돌리고 나서야
    알아채는 낭비를 방지합니다.
    """
    cfg = Config()
    market = cfg.get("market.target")
    tickers = cfg.get(f"market.tickers.{market}", [])
    logger.info(
        "\n===== 이번 실행에 적용되는 설정 =====\n"
        f"  market.target            = {market}\n"
        f"  종목 수                   = {len(tickers)} ({tickers[:5]}{'...' if len(tickers) > 5 else ''})\n"
        f"  data.start_date          = {cfg.get('data.start_date')}\n"
        f"  data.end_date            = {cfg.get('data.end_date') or '오늘'}\n"
        f"  features.target.horizon_days          = {cfg.get('features.target.horizon_days')}\n"
        f"  features.target.classification_threshold = {cfg.get('features.target.classification_threshold')}\n"
        f"  model.classifier_type / regressor_type = "
        f"{cfg.get('model.classifier_type')} / {cfg.get('model.regressor_type')}\n"
        f"  backtest.signal_buy_threshold / sell_threshold = "
        f"{cfg.get('backtest.signal_buy_threshold')} / {cfg.get('backtest.signal_sell_threshold')}\n"
        "======================================"
    )


def build_raw_features(ticker: str, end_date: str | None = None) -> tuple[pd.DataFrame, list[str]]:
    """한 종목에 대해 수집 -> 기술적 지표 계산까지만 합니다 (타겟 라벨링 이전).

    상대강도(RelativeStrengthEngineer)는 여러 종목을 동시에 봐야 계산할 수
    있어서, 이 함수에서는 종목 단독으로 가능한 부분까지만 처리하고
    build_all_datasets()에서 전체 종목을 모아 상대강도를 추가합니다.

    Args:
        end_date: None이면 config.yaml의 data.end_date(백테스트 재현성을
                  위해 보통 고정된 과거 날짜)를 씁니다. 실거래(모의투자)는
                  항상 최신 데이터로 학습해야 하므로, 호출부에서 오늘 날짜를
                  명시적으로 넘겨서 이 config 값을 무시해야 합니다.
    """
    cfg = Config()
    collector = get_collector()

    raw_df = collector.fetch_with_cache(
        ticker,
        start_date=cfg.get("data.start_date"),
        end_date=end_date if end_date is not None else cfg.get("data.end_date"),
        interval=cfg.get("data.interval", "1d"),
    )

    fe = TechnicalFeatureEngineer()
    feat_df = fe.transform(raw_df)

    return feat_df, fe.feature_names_


def build_all_datasets(tickers: list[str]) -> tuple[dict[str, pd.DataFrame], list[str]]:
    """전체 종목에 대해 raw features -> 상대강도(cross-sectional) -> 타겟 라벨링까지 완료합니다.

    상대강도는 전체 종목을 동시에 놓고 비교해야 하므로, 이 함수에서
    한꺼번에 처리하는 게 build_dataset()을 종목별로 따로 부르는 것과의
    핵심 차이입니다.
    """
    feat_dfs = {}
    technical_columns = None
    for ticker in tickers:
        feat_df, feat_cols = build_raw_features(ticker)
        feat_dfs[ticker] = feat_df
        technical_columns = feat_cols  # 모든 종목이 동일한 기술지표 셋을 쓴다고 가정

    rs_engineer = RelativeStrengthEngineer()
    feat_dfs_with_rs = rs_engineer.transform(feat_dfs)
    feature_columns = technical_columns + rs_engineer.feature_names_

    labeler = TargetLabeler()
    datasets = {
        ticker: labeler.transform(df) for ticker, df in feat_dfs_with_rs.items()
    }

    return datasets, feature_columns


def build_dataset(ticker: str, end_date: str | None = None) -> tuple[pd.DataFrame, list[str]]:
    """한 종목에 대해 수집 -> 피처(상대강도 제외) -> 타겟 라벨링까지 끝낸 데이터셋을 만듭니다.

    주의: 실거래(run_paper_trading)는 종목마다 독립적으로 최신 데이터를
    받아오는 구조라, 여러 종목을 동시에 봐야 하는 상대강도를 아직 반영하지
    못합니다 (TODO: TradingExecutor를 여러 종목을 한 사이클에서 함께 처리
    하도록 개선하면 추가 가능). 그래서 백테스트(build_all_datasets)와
    피처 구성이 다르다는 점을 인지하고 있어야 합니다.
    """
    feat_df, feat_cols = build_raw_features(ticker, end_date=end_date)
    labeler = TargetLabeler()
    final_df = labeler.transform(feat_df)
    return final_df, feat_cols


def run_backtest() -> None:
    log_effective_config()
    cfg = Config()
    tickers = cfg.get(f"market.tickers.{cfg.get('market.target')}", [])
    logger.info(f"백테스트 대상 종목: {tickers}")

    datasets, feature_columns = build_all_datasets(tickers)

    # 워크포워드: 가장 단순하게 첫 종목 기준으로 split을 정하고 전 종목에 동일 적용
    # (종목마다 상장일이 다르면 더 정교한 정렬이 필요 -> TODO 추후 개선)
    reference_ticker = tickers[0]
    splitter = WalkForwardSplitter()
    splits = splitter.split(datasets[reference_ticker])

    all_metrics = []
    for split in splits:
        logger.info(f"\n===== Split {split.split_number} 학습/평가 시작 =====")

        clf = get_classifier()
        reg = get_regressor()

        # 첫 종목 기준 train 인덱스로 전 종목을 동일 기간으로 잘라 학습 (단순화된 버전)
        train_frames_X, train_frames_y_class, train_frames_y_return = [], [], []
        for ticker, df in datasets.items():
            train_df = df.loc[df.index.intersection(split.train_index)]
            if train_df.empty:
                continue
            train_frames_X.append(train_df[feature_columns])
            train_frames_y_class.append(train_df["target_class"])
            train_frames_y_return.append(train_df["target_return"])

        X_train = pd.concat(train_frames_X)
        y_train_class = pd.concat(train_frames_y_class)
        y_train_return = pd.concat(train_frames_y_return)

        clf.fit(X_train, y_train_class)
        reg.fit(X_train, y_train_return)

        # --- 모델 예측 정확도 평가 (재무성과와 별개로, "얼마나 잘 맞히는가" 자체를 측정) ---
        test_frames_X, test_frames_y_class, test_frames_y_return = [], [], []
        for ticker, df in datasets.items():
            test_df = df.loc[df.index.intersection(split.test_index)]
            if test_df.empty:
                continue
            test_frames_X.append(test_df[feature_columns])
            test_frames_y_class.append(test_df["target_class"])
            test_frames_y_return.append(test_df["target_return"])

        X_test = pd.concat(test_frames_X)
        y_test_class = pd.concat(test_frames_y_class)
        y_test_return = pd.concat(test_frames_y_return)

        clf_proba = clf.predict_proba(X_test)
        reg_pred = reg.predict(X_test)

        clf_eval = evaluation.classifier_metrics(y_test_class, clf_proba)
        reg_eval = evaluation.regressor_metrics(y_test_return, reg_pred)
        logger.info(evaluation.format_report(split.split_number, clf_eval, reg_eval))

        # --- 오버피팅 진단: 같은 지표를 훈련셋에도 적용해서 훈련/테스트를 나란히 비교 ---
        # (훈련 AUC가 테스트 AUC보다 훨씬 높으면 오버피팅, 둘 다 낮으면 애초에 신호 부족)
        clf_proba_train = clf.predict_proba(X_train)
        reg_pred_train = reg.predict(X_train)
        clf_eval_train = evaluation.classifier_metrics(y_train_class, clf_proba_train)
        reg_eval_train = evaluation.regressor_metrics(y_train_return, reg_pred_train)

        auc_gap = clf_eval_train["auc"] - clf_eval["auc"]
        corr_gap = reg_eval_train["correlation"] - reg_eval["correlation"]
        logger.info(
            f"[오버피팅 진단] 훈련 AUC={clf_eval_train['auc']:.3f} vs 테스트 AUC={clf_eval['auc']:.3f} "
            f"(격차={auc_gap:+.3f}) | 훈련 상관계수={reg_eval_train['correlation']:.3f} "
            f"vs 테스트 상관계수={reg_eval['correlation']:.3f} (격차={corr_gap:+.3f})"
        )

        # 이 split의 test 구간 데이터만 잘라서 백테스트
        test_data = {
            ticker: df.loc[df.index.intersection(split.test_index)]
            for ticker, df in datasets.items()
        }
        test_data = {k: v for k, v in test_data.items() if not v.empty}

        engine_cls = RankingBacktestEngine if cfg.get("strategy.type") == "ranking" else BacktestEngine
        engine = engine_cls(classifier=clf, regressor=reg, feature_columns=feature_columns)
        portfolio = engine.run(test_data)

        result = metrics.summary(portfolio.equity_curve())
        result["split"] = split.split_number
        result["clf_accuracy"] = clf_eval["accuracy"]
        result["clf_auc"] = clf_eval["auc"]
        result["clf_auc_train"] = clf_eval_train["auc"]
        result["clf_auc_gap"] = auc_gap
        result["reg_correlation"] = reg_eval["correlation"]
        result["reg_correlation_train"] = reg_eval_train["correlation"]
        all_metrics.append(result)
        logger.info(f"Split {split.split_number} 재무성과: {result}")

    logger.info("\n===== 전체 워크포워드 결과 요약 =====")
    for r in all_metrics:
        logger.info(r)

    avg_accuracy = sum(r["clf_accuracy"] for r in all_metrics) / len(all_metrics)
    avg_auc = sum(r["clf_auc"] for r in all_metrics) / len(all_metrics)
    avg_auc_train = sum(r["clf_auc_train"] for r in all_metrics) / len(all_metrics)
    avg_auc_gap = sum(r["clf_auc_gap"] for r in all_metrics) / len(all_metrics)
    avg_correlation = sum(r["reg_correlation"] for r in all_metrics) / len(all_metrics)
    avg_correlation_train = sum(r["reg_correlation_train"] for r in all_metrics) / len(all_metrics)
    logger.info(
        f"\n평균 분류 정확도={avg_accuracy:.3f}, 평균 AUC={avg_auc:.3f}, "
        f"평균 회귀 상관계수={avg_correlation:.3f}"
    )
    logger.info(
        f"\n===== 오버피팅 진단 (전체 fold 평균) =====\n"
        f"  훈련 AUC = {avg_auc_train:.3f}  vs  테스트 AUC = {avg_auc:.3f}  (격차 = {avg_auc_gap:+.3f})\n"
        f"  훈련 상관계수 = {avg_correlation_train:.3f}  vs  테스트 상관계수 = {avg_correlation:.3f}"
    )
    if avg_auc_train > 0.75 and avg_auc_gap > 0.15:
        logger.warning(
            "판정: 오버피팅 의심. 훈련 AUC는 높은데 테스트에서 크게 떨어집니다. "
            "max_depth/num_leaves를 줄이거나 피처 수를 줄여보세요 (model.lightgbm_classifier 설정)."
        )
    elif avg_auc_train < 0.55:
        logger.warning(
            "판정: 오버피팅이 아니라 애초에 신호 부족. 훈련 AUC 자체가 낮아서 "
            "모델이 훈련 데이터에서도 뚜렷한 패턴을 못 찾고 있습니다. "
            "지금 피처로는 한계에 가까울 수 있음 -> 새로운 데이터 소스가 필요할 가능성."
        )
    else:
        logger.info("판정: 훈련/테스트 격차가 크지 않아 오버피팅은 아닌 것으로 보입니다.")

    logger.info(
        "해석 가이드: AUC가 0.5~0.52 근처면 사실상 랜덤에 가까움 -> 피처/데이터보다 "
        "타겟 정의(horizon_days, threshold)나 예측 난이도 자체를 재검토 필요. "
        "AUC는 0.55+ 인데 재무성과가 나쁘면 -> 임계값/포지션사이징 문제. "
        "훈련 성능은 좋은데 테스트에서 확 떨어지면 -> 오버피팅(피처 축소/정규화 필요)."
    )


def run_paper_trading() -> None:
    """가장 최근 데이터로 모델을 학습하고, 모의투자 루프를 시작합니다."""
    log_effective_config()
    cfg = Config()
    tickers = cfg.get(f"market.tickers.{cfg.get('market.target')}", [])

    # 실거래는 config.yaml의 data.end_date(백테스트 재현성을 위해 고정된
    # 과거 날짜일 수 있음)를 무시하고, 항상 오늘 날짜까지의 최신 데이터로
    # 학습해야 합니다.
    today_str = datetime.now().strftime("%Y-%m-%d")
    logger.info(f"실거래 학습 데이터 기준일: {today_str} (config의 data.end_date 무시)")

    datasets = {}
    feature_columns = None
    for ticker in tickers:
        df, feat_cols = build_dataset(ticker, end_date=today_str)
        datasets[ticker] = df
        feature_columns = feat_cols

    clf = get_classifier()
    reg = get_regressor()

    X_train = pd.concat([df[feature_columns] for df in datasets.values()])
    y_train_class = pd.concat([df["target_class"] for df in datasets.values()])
    y_train_return = pd.concat([df["target_return"] for df in datasets.values()])

    clf.fit(X_train, y_train_class)
    reg.fit(X_train, y_train_return)

    collector = get_collector()
    fe = TechnicalFeatureEngineer()
    broker = get_broker()

    executor = TradingExecutor(
        classifier=clf,
        regressor=reg,
        feature_engineer=fe,
        data_collector=collector,
        broker=broker,
        tickers=tickers,
        feature_columns=feature_columns,
    )

    executor.run_loop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ML 기반 주식 자동매매 프로젝트")
    parser.add_argument(
        "--mode", choices=["backtest", "paper"], default="backtest",
        help="backtest: 워크포워드 백테스트만 실행 / paper: 학습 후 모의투자 루프 시작",
    )
    args = parser.parse_args()

    if args.mode == "backtest":
        run_backtest()
    else:
        run_paper_trading()
