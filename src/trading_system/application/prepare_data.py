from collections import Counter
from datetime import date, datetime, time
from pathlib import Path

from trading_system.application.research_service import ResearchRequest, ResearchService
from trading_system.application.universe_refresh import UniverseRefresh
from trading_system.data.repository import ParquetRepository
from trading_system.data.types import KST, DataError, DataSet, DateSpan, kr_symbol
from trading_system.data.universe_files import UniverseStore
from trading_system.domain.market import Market
from trading_system.infrastructure.settings import Settings


def prepare_data(
    settings: Settings,
    span: DateSpan,
    signal_time: time,
    *,
    preview_symbol: str | None,
    universe_zip: Path | None,
) -> dict[str, object]:
    root = settings.data_root
    store = UniverseStore(root / "universe")
    months = []
    month = span.start.replace(day=1)
    while month <= span.end:
        months.append(month)
        if month == span.end.replace(day=1):
            break
        month = date(month.year + month.month // 12, month.month % 12 + 1, 1)
    if universe_zip is not None:
        if len(months) != 1:
            raise DataError("ZIP을 가져올 때는 기간을 한 달 안으로 지정하세요.")
        UniverseRefresh(store, settings.universe).import_bundle(
            months[0], universe_zip.read_bytes()
        )

    universe: dict[str, object] = {}
    missing = []
    members: set[str] = set()
    for month in months:
        snapshot = store.load(month)
        if snapshot is None or snapshot.preliminary:
            missing.append(month.isoformat())
            snapshot = store.load(month, preliminary=True)
        if snapshot is None:
            universe[month.isoformat()] = None
            continue
        included = [row for row in snapshot.rows if row.included]
        members.update(row.symbol for row in included)
        universe[month.isoformat()] = {
            "cutoff": snapshot.cutoff,
            "source": snapshot.source,
            "preliminary": snapshot.preliminary,
            "included": {
                market.value: sum(row.market is market for row in included) for market in Market
            },
        }
    repo = ParquetRepository(root / "toss")
    prices = set(repo.keys(DataSet.RAW_PRICE))
    flows = set(repo.keys(DataSet.FLOW))
    report: dict[str, object] = {
        "start": span.start,
        "end": span.end,
        "signal_time_kst": signal_time,
        "universe": universe,
        "missing_verified_months": missing,
        "raw_price_symbols": len(prices),
        "flow_symbols": len(flows),
        "members_without_raw_prices": sorted(members - prices),
        "members_without_flow": sorted(members - flows),
        "training": False,
    }
    if missing and preview_symbol is None:
        return report | {"outcome": "missing-verified-universe"}

    preview = preview_symbol is not None
    request = ResearchRequest(
        kr_symbol(preview_symbol) if preview_symbol is not None else "",
        span,
        DataSet.RAW_PRICE,
        settings.strategy.horizons,
        ("price", "volatility", "flow"),
        signal_time,
        datetime.now(KST),
        preview=preview,
        verified_universe=not preview,
    )
    service = ResearchService(root)
    result = service.calculate(request)
    feature_keys = {(row.symbol, row.session) for row in result.features}
    usable = Counter(
        label.horizon
        for label in result.labels
        if (label.symbol, label.signal_session) in feature_keys
    )
    report.update(
        market_sessions=result.coverage,
        feature_rows=len(result.features),
        label_rows=len(result.labels),
        matched_label_rows={str(horizon): usable[horizon] for horizon in request.horizons},
    )
    if preview and result.features:
        return report | {"outcome": "preview", "bundle": service.save(result, request)}
    if result.training and all(usable[horizon] for horizon in request.horizons):
        return report | {
            "outcome": "training",
            "training": True,
            "bundle": service.save(result, request),
        }
    return report | {"outcome": "insufficient-point-in-time-observations"}
