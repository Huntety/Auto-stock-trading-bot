from dataclasses import asdict
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any

import lightgbm as lgb
import numpy as np
import sklearn  # type: ignore[import-untyped]

from trading_system.application.market_models import (
    SIGNAL_TIME,
    benchmark_bars,
    predict_regime,
    train_regime,
)
from trading_system.application.model_training import features_of, make_matrix, stock_models
from trading_system.data.model_store import ModelStore, ResearchBundle, write_json
from trading_system.data.types import KST, DataError
from trading_system.data.universe_files import UniverseStore
from trading_system.domain.market import Market
from trading_system.domain.models import ModelPolicy


class ModelService:
    def __init__(self, root: Path, policy: ModelPolicy) -> None:
        self.root = root
        self.policy = policy
        self.store = ModelStore(root)

    def train_stocks(self, bundle: ResearchBundle, horizons: tuple[int, ...]) -> dict[str, Any]:
        with self.store.new_run("experiments") as (key, path):
            parts = stock_models(path, bundle, self.policy, horizons)
            source = {
                "bundle": bundle.path.name,
                "start": bundle.start,
                "end": bundle.end,
                "as_of": bundle.as_of,
                "price_basis": bundle.price_basis,
                "signal_time_kst": bundle.signal_time.isoformat(),
            }
            manifest = self._save_model(key, path, "stocks", parts, source)
        return manifest

    def train_market(
        self, market: Market, start: date, end: date, *, as_of: datetime
    ) -> dict[str, Any]:
        if start > end or as_of.utcoffset() is None or end > as_of.astimezone(KST).date():
            raise DataError("학습 기간과 지수 데이터 기준일을 확인하세요.")
        bars = benchmark_bars(self.root, market)
        with self.store.new_run("experiments") as (key, path):
            parts = train_regime(path, bars, self.policy, start, end, as_of, SIGNAL_TIME)
            source = {
                "market": market.value,
                "dataset": "toss/benchmark-candles",
                "start": start,
                "end": end,
                "as_of": as_of,
                "signal_time_kst": SIGNAL_TIME.isoformat(),
            }
            manifest = self._save_model(key, path, "market", parts, source)
        return manifest

    def _save_model(
        self,
        key: str,
        path: Path,
        family: str,
        parts: dict[str, Any],
        source: dict[str, Any],
    ) -> dict[str, Any]:
        manifest = {
            "schema": 1,
            "id": key,
            "family": family,
            "created_at": datetime.now(UTC),
            "stage": "experiment",
            "source": source,
            "parts": parts,
            "settings": asdict(self.policy),
            "libraries": {"lightgbm": lgb.__version__, "scikit-learn": sklearn.__version__},
            "predict_after": max(part["split"]["evaluated_through"] for part in parts.values()),
        }
        write_json(path / "manifest.json", manifest)
        return manifest

    def predict_stocks(self, model_id: str, bundle: ResearchBundle, day: date) -> dict[str, Any]:
        path, model = self.store.version(model_id)
        if model["family"] != "stocks":
            raise DataError("종목 예측용 모델을 선택하세요.")
        if not bundle.start <= day <= bundle.end or day <= date.fromisoformat(
            model["predict_after"]
        ):
            raise DataError("모델 검증 라벨이 확정된 날짜 이후의 특징을 선택하세요.")
        cutoff = datetime.combine(day, bundle.signal_time, KST)
        if bundle.as_of < cutoff:
            raise DataError("선택한 특징 자료가 신호 시각 이전에 생성되었습니다.")
        source = model["source"]
        if (
            bundle.price_basis != source["price_basis"]
            or bundle.signal_time.isoformat() != source["signal_time_kst"]
        ):
            raise DataError("학습 자료와 동일한 가격 기준과 신호 시각의 특징을 선택하세요.")

        rows = bundle.rows("features", filters=[("session", "=", day)])
        if not rows:
            raise DataError("선택한 날짜의 특징 행이 없습니다.")
        columns = set(rows[0])
        parts = model["parts"]
        missing = sorted({name for part in parts.values() for name in part["features"]} - columns)
        if missing:
            raise DataError(f"학습에 사용된 특징 열이 없습니다. {', '.join(missing)}")
        values = {}
        for row in rows:
            symbol = row["symbol"]
            if symbol in values:
                raise DataError("예측 특징에 중복 종목이 있습니다.")
            values[symbol] = features_of(row, keys=frozenset({"symbol", "session"}))

        rows_by_symbol: dict[str, dict[str, Any]] = {
            symbol: {
                "symbol": symbol,
                "rank_score": None,
                "rank": None,
                "top_percent": None,
                "returns": {},
            }
            for symbol in values
        }
        symbols = list(values)
        for name, part in parts.items():
            horizon = part["horizon"]
            if name not in {"rank", f"return_{horizon}"} or type(horizon) is not int:
                raise DataError("지원하지 않는 종목 예측 모델입니다.")
            matrix = make_matrix(list(values.values()), part["features"])
            usable = ~np.isnan(matrix).all(axis=1)
            if not usable.any():
                raise DataError(f"{part['label']}에 사용할 관측 특징이 없습니다.")
            booster = lgb.Booster(model_file=str(path / f"{name}.txt"))
            scores = np.asarray(booster.predict(matrix[usable], num_threads=1), dtype=np.float64)
            for position, score in zip(np.flatnonzero(usable), scores, strict=True):
                row = rows_by_symbol[symbols[int(position)]]
                if name == "rank":
                    row["rank_score"] = float(score)
                else:
                    row["returns"][str(horizon)] = float(score)

        expected: dict[str, Market] = {}
        month = UniverseStore(self.root / "universe").load(day.replace(day=1))
        if month and not month.preliminary and month.cutoff < day and bundle.verified_universe:
            expected = {row.symbol: row.market for row in month.rows if row.included}
        ranked = sorted(
            (row for row in rows_by_symbol.values() if row["rank_score"] is not None),
            key=lambda row: (-row["rank_score"], row["symbol"]),
        )
        complete = (
            not bundle.price_preview
            and len(expected) > 1
            and expected.keys() == {row["symbol"] for row in ranked}
        )
        if complete:
            rank = 1
            for index, row in enumerate(ranked):
                if index and row["rank_score"] != ranked[index - 1]["rank_score"]:
                    rank = index + 1
                row["rank"] = rank
                row["top_percent"] = rank / len(ranked)

        for symbol, row in rows_by_symbol.items():
            row["market"] = expected[symbol].value if symbol in expected else None
        output = ranked + [
            row for row in rows_by_symbol.values() if row["rank_score"] is None and row["returns"]
        ]
        return self._save_prediction(
            model_id,
            "stocks",
            day,
            output,
            {
                "bundle": bundle.path.name,
                "as_of": bundle.as_of,
                "price_basis": bundle.price_basis,
                "signal_time_kst": bundle.signal_time.isoformat(),
                "preview": bundle.price_preview or not bundle.verified_universe,
                "complete_universe": complete,
                "expected_symbols": len(expected),
                "scored_symbols": len(ranked),
            },
        )

    def predict_market(self, model_id: str, day: date, *, as_of: datetime) -> dict[str, Any]:
        path, model = self.store.version(model_id)
        if model["family"] != "market" or day <= date.fromisoformat(model["predict_after"]):
            raise DataError("시장 국면 모델과 검증 종료일 이후의 거래일을 선택하세요.")
        market = Market(model["source"]["market"])
        signal_time = time.fromisoformat(model["source"]["signal_time_kst"])
        output = predict_regime(
            path,
            benchmark_bars(self.root, market),
            day,
            signal_time,
            as_of,
            ModelPolicy(**model["settings"]),
        )
        return self._save_prediction(
            model_id,
            "market",
            day,
            [{"market": market, **output}],
            {
                "market": market,
                "as_of": as_of,
                "signal_time_kst": signal_time.isoformat(),
            },
        )

    def _save_prediction(
        self,
        model_id: str,
        family: str,
        day: date,
        rows: list[dict[str, Any]],
        source: dict[str, Any],
    ) -> dict[str, Any]:
        with self.store.new_run("predictions") as (key, path):
            manifest = {
                "schema": 1,
                "id": key,
                "created_at": datetime.now(UTC),
                "stage": "experiment",
                "model_id": model_id,
                "family": family,
                "session": day,
                "source": source,
                "rows": rows,
            }
            write_json(path / "manifest.json", manifest)
        return manifest
