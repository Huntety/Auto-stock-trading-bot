from collections.abc import Mapping
from dataclasses import asdict
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any
from uuid import uuid4

import lightgbm as lgb
import numpy as np

from trading_system.application.market_models import (
    BENCHMARK_FEATURES,
    REGIMES,
    SIGNAL_TIME,
    benchmark_bars,
    classify,
    fit_logistic,
    regime_samples,
)
from trading_system.application.model_training import load_stock_samples, make_matrix
from trading_system.application.validation_metrics import Metrics, fold_audit
from trading_system.application.validation_replay import replay_scores
from trading_system.application.validation_splits import validation_plan
from trading_system.application.validation_stocks import stock_cohorts, stocks_for_fold
from trading_system.data.model_store import ResearchBundle, read_json, write_json
from trading_system.data.types import KST, DataError
from trading_system.domain.backtest import BacktestPolicy
from trading_system.domain.market import Market
from trading_system.domain.models import ModelPolicy
from trading_system.domain.validation import ValidationMethod, ValidationPolicy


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
    ) -> dict[str, Any]:
        if horizon <= 0 or top_k < 1:
            raise DataError("예측 기간과 상위 종목 수를 확인하세요.")
        samples = load_stock_samples(bundle, {horizon}).get(horizon, [])
        cohorts = stock_cohorts(samples)
        if not cohorts:
            raise DataError("선택 기간에 순위 라벨과 모멘텀이 있는 완전한 종목 그룹이 없습니다.")
        indices = {market: benchmark_bars(self.root, market) for market in Market}
        calendar = sorted(set().union(*(series.keys() for series in indices.values())))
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
            scores, features, fold_predictions = stocks_for_fold(
                fold, cohorts, self.models, top_k, indices, bundle.as_of, ablated
            )
            combined.merge(scores)
            report = fold_audit(fold)
            report["features"] = features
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
    ) -> dict[str, Any]:
        if as_of.utcoffset() is None or start > end:
            raise DataError("거래일 범위와 자료 기준 시각을 확인하세요.")
        bars = benchmark_bars(self.root, market)
        entries = regime_samples(bars, self.models, start, end, as_of, SIGNAL_TIME)
        rows = {row.day: row for row in entries}
        plan = validation_plan(
            {row.day: row.known_at for row in entries}, sorted(bars), SIGNAL_TIME, settings
        )
        combined = Metrics()
        results = []
        for fold in plan.folds:
            train = [rows[day] for day in fold.train]
            test = [rows[day] for day in fold.test]
            model, mean, scale = fit_logistic(train, self.models, BENCHMARK_FEATURES)
            matrix = make_matrix([row.values for row in test], BENCHMARK_FEATURES)
            probabilities = model.predict_proba((matrix - mean) / scale)
            majority = int(np.argmax(np.bincount([int(row.target) for row in train])))
            scores = Metrics()
            trend = self.models.regime_threshold
            for row, prediction in zip(test, probabilities, strict=True):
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
                scores.add("20일 규칙 기준", "정확도", float(rule == truth), 1)
                scores.add("학습 다수 클래스", "정확도", float(majority == truth), 1)
            combined.merge(scores)
            report = fold_audit(fold)
            report["features"] = {"전체": list(BENCHMARK_FEATURES)}
            report["scores"] = scores.summary()
            results.append(report)
        return self._save(
            {
                "kind": "regime",
                "horizon": self.models.regime_horizon,
                "source": {
                    "market": market,
                    "start": start,
                    "end": end,
                    "as_of": as_of,
                    "signal_time_kst": SIGNAL_TIME.isoformat(),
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
