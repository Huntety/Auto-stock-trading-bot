from collections.abc import Mapping
from dataclasses import asdict
from datetime import UTC, date, datetime, time
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import uuid4

import lightgbm as lgb
import numpy as np

from trading_system.application.advanced_regimes import hmm_probabilities
from trading_system.application.market_models import (
    BENCHMARK_FEATURES,
    REGIMES,
    SIGNAL_TIME,
    benchmark_bars,
    classify,
    fit_logistic,
    regime_samples,
)
from trading_system.application.model_training import (
    load_stock_samples,
    make_matrix,
    stock_feature_rows,
)
from trading_system.application.ppo_study import PPO, ppo_for_fold
from trading_system.application.sequence_validation import CausalWindows
from trading_system.application.validation_metrics import Metrics, fold_audit
from trading_system.application.validation_replay import replay_scores
from trading_system.application.validation_splits import validation_plan
from trading_system.application.validation_stocks import stock_cohorts, stocks_for_fold
from trading_system.data.model_store import ResearchBundle, read_json, write_json
from trading_system.data.types import KST, DataError
from trading_system.domain.backtest import BacktestPolicy
from trading_system.domain.market import Market
from trading_system.domain.models import ModelPolicy
from trading_system.domain.validation import AdvancedPolicy, ValidationMethod, ValidationPolicy


class ValidationService:
    def __init__(self, root: Path, models: ModelPolicy, backtest: BacktestPolicy) -> None:
        self.root = root
        self.models = models
        self.backtest = backtest
        self.reports = root / "validation"

    def stock_study(
        self,
        bundle: ResearchBundle,
        settings: ValidationPolicy,
        horizon: int,
        top_k: int,
        *,
        ablated: frozenset[str] = frozenset(),
        replay: bool = False,
        advanced: AdvancedPolicy | None = None,
    ) -> dict[str, Any]:
        if horizon <= 0 or top_k < 1:
            raise DataError("예측 기간과 상위 종목 수를 확인하세요.")
        if advanced is not None and settings.method is ValidationMethod.PURGED_CV:
            raise DataError("고급 비교는 워크포워드와 최종 홀드아웃에서 실행할 수 있습니다.")
        feature_rows = stock_feature_rows(bundle) if advanced is not None else None
        samples = load_stock_samples(bundle, {horizon}, features=feature_rows).get(horizon, [])
        cohorts = stock_cohorts(samples)
        if not cohorts:
            raise DataError("선택 기간에 순위 라벨과 모멘텀이 있는 완전한 종목 그룹이 없습니다.")
        indices = {market: benchmark_bars(self.root, market) for market in Market}
        calendar = sorted(set().union(*(series.keys() for series in indices.values())))
        windows = (
            CausalWindows(calendar, feature_rows, advanced)
            if feature_rows is not None and advanced is not None
            else None
        )
        outcomes = {
            day: max(
                max(row.known_at, datetime.combine(row.exit_day, time.min, KST)) for row in rows
            )
            for day, rows in cohorts.items()
        }
        plan = validation_plan(outcomes, calendar, bundle.signal_time, settings)
        selected = set().union(*(row.values.keys() for rows in cohorts.values() for row in rows))
        if not ablated <= selected:
            raise DataError("선택한 특징 제외 항목이 자료에 없습니다.")

        fold_reports: list[dict[str, Any]] = []
        combined = Metrics()
        predictions: dict[str, dict[date, dict[str, float]]] = {}
        notes = []
        for fold in plan.folds:
            started = perf_counter()
            scores, features, fold_predictions = stocks_for_fold(
                fold,
                cohorts,
                self.models,
                top_k,
                indices,
                bundle.as_of,
                ablated,
                windows=windows,
                keep_scores=replay,
            )
            if advanced is not None:
                ppo_for_fold(scores, fold, cohorts, self.backtest, top_k, self.models.seed)
            combined.merge(scores)
            report = fold_audit(fold)
            report["features"] = features
            report["fit_seconds"] = round(perf_counter() - started, 3)
            report["scores"] = self._stock_summary(scores, len(fold.test))
            fold_reports.append(report)
            if replay:
                for name, daily in fold_predictions.items():
                    predictions.setdefault(name, {}).update(daily)

        test_days = sum(len(fold.test) for fold in plan.folds)
        summary = self._stock_summary(combined, test_days)
        missing = sorted(
            market.value
            for market in Market
            if not any(row["model"] == market.value for row in summary)
        )
        if missing:
            notes.append(
                f"검증 거래일 전체에 일치하는 지수 수익률이 부족합니다. {', '.join(missing)}"
            )
        if advanced is not None and not any(row["model"] == PPO for row in summary):
            notes.append("겹치지 않는 학습 보유 구간이 부족해 PPO 지표를 생략했습니다.")
        if replay and settings.method is ValidationMethod.PURGED_CV:
            notes.append("거래비용·리스크 재생은 시간 순서 검증에서 제공합니다.")
        sensitivity: list[dict[str, Any]] = []
        if replay and settings.method is not ValidationMethod.PURGED_CV:
            try:
                sensitivity = replay_scores(
                    self.root,
                    cohorts,
                    predictions,
                    indices,
                    self.backtest,
                    horizon,
                    top_k,
                    bundle.signal_time,
                )
            except DataError as error:
                notes.append(str(error))

        return self._save(
            {
                "kind": "stocks",
                "horizon": horizon,
                "top_k": top_k,
                "source": {
                    "bundle": bundle.path.name,
                    "start": bundle.start,
                    "end": bundle.end,
                    "as_of": bundle.as_of,
                    "price_basis": bundle.price_basis,
                    "signal_time_kst": bundle.signal_time.isoformat(),
                },
                "settings": asdict(settings),
                "candidate_days": len({row.day for row in samples}),
                "eligible_days": len(cohorts),
                "excluded_features": sorted(ablated),
                "advanced": asdict(advanced) if advanced is not None else None,
                "policy_costs": asdict(self.backtest) if advanced is not None else None,
                "reserved_holdout": plan.holdout,
                "holdout_boundary_excluded": plan.boundary_excluded,
                "folds": fold_reports,
                "summary": summary,
                "notes": notes,
                "sensitivity": sensitivity,
            }
        )

    def regime_study(
        self,
        market: Market,
        settings: ValidationPolicy,
        start: date,
        end: date,
        *,
        as_of: datetime,
        advanced: bool = False,
        signal_time: time = SIGNAL_TIME,
    ) -> dict[str, Any]:
        if advanced and settings.method is ValidationMethod.PURGED_CV:
            raise DataError("지수 HMM 비교는 시간 순서 검증에서 제공합니다.")
        if as_of.utcoffset() is None or start > end:
            raise DataError("거래일 범위와 자료 기준 시각을 확인하세요.")
        bars = benchmark_bars(self.root, market)
        entries = regime_samples(bars, self.models, start, end, as_of, signal_time)
        rows = {row.day: row for row in entries}
        plan = validation_plan(
            {row.day: row.known_at for row in entries}, sorted(bars), signal_time, settings
        )
        combined = Metrics()
        calendar = {day: index for index, day in enumerate(sorted(bars))}
        results = []
        for fold in plan.folds:
            started = perf_counter()
            train = [rows[day] for day in fold.train]
            test = [rows[day] for day in fold.test]
            model, mean, scale = fit_logistic(train, self.models, BENCHMARK_FEATURES)
            matrix = make_matrix([row.values for row in test], BENCHMARK_FEATURES)
            probabilities = model.predict_proba((matrix - mean) / scale)
            hmm = hmm_probabilities(train, test, calendar) if advanced else None
            majority = int(np.argmax(np.bincount([int(row.target) for row in train])))
            scores = Metrics()
            trend = self.models.regime_threshold
            for index, (row, prediction) in enumerate(zip(test, probabilities, strict=True)):
                truth = int(row.target)
                rule = REGIMES.index(classify(float(row.values["return_20d"] or 0), trend))
                scores.add(
                    "Logistic Regression", "정확도", float(np.argmax(prediction) == truth), 1
                )
                scores.add(
                    "Logistic Regression",
                    "Log loss",
                    float(-np.log(max(1e-15, prediction[truth]))),
                    1,
                )
                if hmm is not None:
                    scores.add("Gaussian HMM", "정확도", float(np.argmax(hmm[index]) == truth), 1)
                    scores.add(
                        "Gaussian HMM", "Log loss", float(-np.log(max(1e-15, hmm[index, truth]))), 1
                    )
                scores.add("20일 규칙 기준", "정확도", float(rule == truth), 1)
                scores.add("학습 다수 클래스", "정확도", float(majority == truth), 1)
            combined.merge(scores)
            report = fold_audit(fold)
            report["features"] = {"전체": list(BENCHMARK_FEATURES)}
            report["fit_seconds"] = round(perf_counter() - started, 3)
            report["scores"] = scores.summary()
            results.append(report)
        return self._save(
            {
                "kind": "regime",
                "advanced": {"hmm_states": 3} if advanced else None,
                "horizon": self.models.regime_horizon,
                "source": {
                    "market": market,
                    "start": start,
                    "end": end,
                    "as_of": as_of,
                    "signal_time_kst": signal_time.isoformat(),
                },
                "settings": asdict(settings),
                "candidate_days": len(rows),
                "eligible_days": len(rows),
                "reserved_holdout": plan.holdout,
                "holdout_boundary_excluded": plan.boundary_excluded,
                "folds": results,
                "summary": combined.summary(),
                "notes": [],
                "sensitivity": [],
            }
        )

    def _stock_summary(self, metrics: Metrics, days: int) -> list[dict[str, str | float | int]]:
        return [
            row
            for row in metrics.summary()
            if row["model"] not in {market.value for market in Market} or row["days"] == days
        ]

    def _save(self, result: dict[str, Any]) -> dict[str, Any]:
        key = uuid4().hex
        document = {
            "schema": 1,
            "id": key,
            "created_at": datetime.now(UTC),
            "model_settings": asdict(self.models),
            "lightgbm": lgb.__version__,
            **result,
        }
        self.reports.mkdir(parents=True, exist_ok=True)
        target = self.reports / f"{key}.json"
        temporary = target.with_suffix(".tmp")
        try:
            write_json(temporary, document)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
        return read_json(target)

    def recent(self) -> Mapping[str, dict[str, Any]]:
        paths = sorted(
            self.reports.glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True
        )
        output = {}
        for path in paths[:20]:
            try:
                report = read_json(path)
            except DataError:
                continue
            if report.get("schema") == 1 and report.get("id") == path.stem:
                output[path.stem] = report
        return output
