import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path
from shutil import rmtree
from typing import Any, Self
from uuid import uuid4

import pyarrow.parquet as pq  # type: ignore[import-untyped]

from trading_system.data.types import DataError, DataSet


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError("expected a JSON object")
    except (OSError, ValueError) as error:
        raise DataError(f"{path.name}을 읽을 수 없습니다. {path.parent.name}") from error
    return value


def write_json(path: Path, value: object) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, default=str, allow_nan=False) + "\n",
        encoding="utf-8",
    )


@dataclass(frozen=True, slots=True)
class ResearchBundle:
    path: Path
    start: date
    end: date
    as_of: datetime
    signal_time: time
    price_basis: DataSet
    training: bool
    verified_universe: bool
    price_preview: bool

    @property
    def label(self) -> str:
        kind = "검증 자료" if self.verified_universe and not self.price_preview else "미리보기"
        return f"{self.start} ~ {self.end} · {kind} · {self.path.name[:8]}"

    @classmethod
    def open(cls, path: Path) -> Self:
        data = read_json(path / "manifest.json")
        try:
            if data["schema"] != 1:
                raise ValueError("unsupported schema")
            flags = [data[name] for name in ("training", "verified_universe", "price_preview")]
            if any(type(flag) is not bool for flag in flags):
                raise ValueError("invalid flags")
            as_of = datetime.fromisoformat(data["as_of"])
            signal_time = time.fromisoformat(data["signal_time_kst"])
            if as_of.utcoffset() is None or signal_time.tzinfo is not None:
                raise ValueError("invalid timestamps")
            start, end = date.fromisoformat(data["start"]), date.fromisoformat(data["end"])
            basis = DataSet(data["price_basis"])
            if start > end or basis not in (DataSet.RAW_PRICE, DataSet.ADJUSTED_PRICE):
                raise ValueError("invalid date range or price basis")
        except (KeyError, TypeError, ValueError) as error:
            raise DataError(f"지원하지 않는 특징 데이터입니다. {path.name}") from error
        return cls(path, start, end, as_of, signal_time, basis, *flags)

    def require_training(self) -> None:
        if not (
            self.path.parent.name == "training"
            and self.training
            and self.verified_universe
            and not self.price_preview
        ):
            raise DataError(
                "시점 검증과 월별 유니버스 검증을 통과한 특징·라벨만 학습할 수 있습니다."
            )

    def rows(self, name: str, **options: Any) -> list[dict[str, Any]]:
        try:
            rows: list[dict[str, Any]] = pq.read_table(
                self.path / f"{name}.parquet", **options
            ).to_pylist()
        except (OSError, ValueError) as error:
            raise DataError(f"{name}.parquet을 읽을 수 없습니다. {self.path.name}") from error
        return rows

    def feature_names(self) -> list[str]:
        try:
            schema = pq.read_schema(self.path / "features.parquet")
        except (OSError, ValueError) as error:
            raise DataError(f"특징 스키마를 읽을 수 없습니다. {self.path.name}") from error
        return sorted(set(schema.names) - {"symbol", "session"})

    def sessions(self, *, after: date) -> list[date]:
        rows = self.rows(
            "features",
            columns=["session"],
            filters=[
                ("session", ">", after),
                ("session", ">=", self.start),
                ("session", "<=", self.end),
            ],
        )
        return sorted({row["session"] for row in rows}, reverse=True)


def research_bundles(data_root: Path, *, training_only: bool) -> list[ResearchBundle]:
    result = []
    for folder in ("training",) if training_only else ("training", "preview"):
        base = data_root / "research" / folder
        for path in base.glob("*/manifest.json"):
            if not re.fullmatch(r"[0-9a-f]{32}", path.parent.name):
                continue
            try:
                bundle = ResearchBundle.open(path.parent)
                if training_only:
                    bundle.require_training()
            except DataError:
                continue
            result.append(bundle)
    return sorted(result, key=lambda bundle: (bundle.end, bundle.as_of), reverse=True)


class ModelStore:
    def __init__(self, data_root: Path) -> None:
        self.root = data_root / "models"

    @contextmanager
    def new_run(self, folder: str) -> Iterator[tuple[str, Path]]:
        base = self.root / folder
        base.mkdir(parents=True, exist_ok=True)
        key = uuid4().hex
        temp = base / f".{key}.tmp"
        temp.mkdir()
        try:
            yield key, temp
            temp.replace(base / key)
        finally:
            if temp.exists():
                rmtree(temp)

    def manifests(self, folder: str) -> list[dict[str, Any]]:
        result = []
        for path in (self.root / folder).glob("*/manifest.json"):
            if not re.fullmatch(r"[0-9a-f]{32}", path.parent.name):
                continue
            try:
                value = read_json(path)
            except DataError:
                continue
            if value.get("schema") == 1 and value.get("id") == path.parent.name:
                result.append(value)
        return sorted(result, key=lambda value: str(value.get("created_at")), reverse=True)

    def version(self, model_id: str) -> tuple[Path, dict[str, Any]]:
        if not re.fullmatch(r"[0-9a-f]{32}", model_id):
            raise DataError("모델 버전 ID가 잘못되었습니다.")
        path = self.root / "experiments" / model_id
        manifest = read_json(path / "manifest.json")
        if manifest.get("schema") != 1 or manifest.get("id") != model_id:
            raise DataError("모델 버전의 저장 형식을 확인하세요.")
        return path, manifest
