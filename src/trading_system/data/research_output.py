import json
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from trading_system.domain.research import FeatureRow, ForwardLabel

LABEL_SCHEMA = pa.schema(
    [
        ("symbol", pa.string()),
        ("market", pa.string()),
        ("signal_session", pa.date32()),
        ("entry_session", pa.date32()),
        ("exit_session", pa.date32()),
        ("horizon", pa.int32()),
        ("absolute_return", pa.float64()),
        ("benchmark_return", pa.float64()),
        ("alpha_return", pa.float64()),
        ("rank_grade", pa.int32()),
        ("available_at", pa.timestamp("us", tz="UTC")),
    ]
)


def save_research(
    root: Path,
    features: list[FeatureRow],
    labels: list[ForwardLabel],
    metadata: dict[str, object],
    *,
    training: bool,
) -> Path:
    base = root / ("training" if training else "preview")
    base.mkdir(parents=True, exist_ok=True)
    key = uuid4().hex
    temp = base / f".{key}.tmp"
    temp.mkdir()
    try:
        names = sorted({name for row in features for name in row.values})
        schema = pa.schema(
            [
                ("symbol", pa.string()),
                ("session", pa.date32()),
                *((name, pa.float64()) for name in names),
            ]
        )
        pq.write_table(
            pa.Table.from_pylist(
                [{"symbol": row.symbol, "session": row.session, **row.values} for row in features],
                schema=schema,
            ),
            temp / "features.parquet",
            compression="zstd",
        )
        pq.write_table(
            pa.Table.from_pylist(
                [asdict(label) for label in labels],
                schema=LABEL_SCHEMA,
            ),
            temp / "labels.parquet",
            compression="zstd",
        )
        (temp / "manifest.json").write_text(
            json.dumps({"schema": 1, **metadata}, ensure_ascii=False, default=str, indent=2),
            encoding="utf-8",
        )
        destination = base / key
        temp.replace(destination)
        return destination
    finally:
        if temp.exists():
            for name in ("features.parquet", "labels.parquet", "manifest.json"):
                (temp / name).unlink(missing_ok=True)
            temp.rmdir()
