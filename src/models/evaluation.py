"""
모델 예측 정확도 평가 — 재무 성과(backtest.metrics)와는 별개로,
"모델이 얼마나 잘 맞히는가" 자체를 측정합니다.

재무 성과가 나빠도 모델 예측력 자체는 괜찮을 수 있고(포지션 사이징/임계값
문제), 반대로 예측력이 형편없는데 우연히 재무 성과가 좋게 나올 수도 있어서
(과최적화) 이 둘을 분리해서 보는 게 중요합니다. 이 모듈은 워크포워드
fold마다 호출해서 "무엇을 먼저 고쳐야 하는지" 근거를 제공하는 용도입니다.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def classifier_metrics(y_true: pd.Series, y_proba: np.ndarray, threshold: float = 0.5) -> dict:
    """분류 모델(상승/하락) 예측 정확도 지표.

    accuracy: 단순 정확도 (베이스라인은 항상 다수 클래스 비율 - 이것보다
              낮으면 모델이 아무것도 학습 못 한 것)
    auc: ROC-AUC. 0.5면 완전 랜덤, 1.0이면 완벽. 실무적으로 0.52~0.55만
         나와도 유의미한 경우가 많음 (금융 데이터는 원래 노이즈가 큼).
    precision_up/recall_up: "상승" 예측을 했을 때 실제로 맞은 비율(precision)과
              실제 상승 중 잡아낸 비율(recall). 매수 신호의 신뢰도를 봄.
    """
    y_pred = (y_proba >= threshold).astype(int)

    accuracy = float((y_pred == y_true).mean())
    majority_baseline = float(max(y_true.mean(), 1 - y_true.mean()))

    tp = int(((y_pred == 1) & (y_true == 1)).sum())
    fp = int(((y_pred == 1) & (y_true == 0)).sum())
    fn = int(((y_pred == 0) & (y_true == 1)).sum())

    precision_up = tp / (tp + fp) if (tp + fp) > 0 else float("nan")
    recall_up = tp / (tp + fn) if (tp + fn) > 0 else float("nan")

    auc = _roc_auc(y_true.values, y_proba)

    return {
        "accuracy": accuracy,
        "majority_baseline": majority_baseline,  # accuracy가 이것보다 높아야 의미 있음
        "auc": auc,
        "precision_up": precision_up,
        "recall_up": recall_up,
        "n_samples": len(y_true),
    }


def regressor_metrics(y_true: pd.Series, y_pred: np.ndarray) -> dict:
    """회귀 모델(예상 수익률) 예측 정확도 지표.

    correlation: 예측값과 실제 수익률의 상관계수. 회귀는 절대값 맞추기보다
                 "상대적으로 유망한 종목을 더 높게 예측하는가"가 중요하므로
                 RMSE보다 이 값이 실전에서는 더 의미 있는 경우가 많음.
    directional_accuracy: 예측 부호(+/-)와 실제 부호가 얼마나 일치하는지.
                 분류기 없이 회귀만으로 방향을 판단해도 되는지 가늠하는 지표.
    rmse: 참고용 절대 오차 크기.
    """
    y_true_arr = y_true.values
    residuals = y_true_arr - y_pred
    rmse = float(np.sqrt(np.mean(residuals ** 2)))

    if np.std(y_pred) < 1e-12 or np.std(y_true_arr) < 1e-12:
        correlation = float("nan")
    else:
        correlation = float(np.corrcoef(y_true_arr, y_pred)[0, 1])

    directional_accuracy = float((np.sign(y_pred) == np.sign(y_true_arr)).mean())

    return {
        "rmse": rmse,
        "correlation": correlation,
        "directional_accuracy": directional_accuracy,
        "n_samples": len(y_true),
    }


def _roc_auc(y_true: np.ndarray, y_score: np.ndarray) -> float:
    """외부 라이브러리 없이 순위 기반으로 ROC-AUC를 계산합니다 (Mann-Whitney U 방식)."""
    n_pos = int(y_true.sum())
    n_neg = len(y_true) - n_pos
    if n_pos == 0 or n_neg == 0:
        return float("nan")

    order = np.argsort(y_score)
    ranks = np.empty(len(y_score))
    ranks[order] = np.arange(1, len(y_score) + 1)

    # 동점(tie) 처리: 같은 점수는 평균 순위를 부여
    _, inverse, counts = np.unique(y_score, return_inverse=True, return_counts=True)
    sum_ranks_per_val = np.zeros(len(counts))
    np.add.at(sum_ranks_per_val, inverse, ranks)
    avg_rank_per_val = sum_ranks_per_val / counts
    ranks = avg_rank_per_val[inverse]

    sum_ranks_pos = ranks[y_true == 1].sum()
    auc = (sum_ranks_pos - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg)
    return float(auc)


def format_report(split_number: int, clf_metrics: dict, reg_metrics: dict) -> str:
    """fold 하나의 평가 결과를 사람이 읽기 좋은 문자열로 정리합니다."""
    lines = [
        f"\n--- Split {split_number} 모델 예측 정확도 ---",
        f"[분류] accuracy={clf_metrics['accuracy']:.3f} "
        f"(다수클래스 기준선={clf_metrics['majority_baseline']:.3f}) "
        f"AUC={clf_metrics['auc']:.3f} "
        f"precision_up={clf_metrics['precision_up']:.3f} "
        f"recall_up={clf_metrics['recall_up']:.3f} "
        f"(n={clf_metrics['n_samples']})",
        f"[회귀] correlation={reg_metrics['correlation']:.3f} "
        f"directional_accuracy={reg_metrics['directional_accuracy']:.3f} "
        f"RMSE={reg_metrics['rmse']:.4f} (n={reg_metrics['n_samples']})",
    ]
    return "\n".join(lines)
