from collections.abc import Callable, Iterable
from datetime import date, datetime, time, timedelta
from hashlib import sha256
from pathlib import Path
from threading import Event, Timer

from trading_system.application.collection import CLOSE_CAPTURE_START
from trading_system.application.research_service import (
    ResearchRequest,
    ResearchResult,
    ResearchService,
)
from trading_system.application.universe_refresh import UniverseRefresh
from trading_system.data.model_store import read_json
from trading_system.data.repository import ParquetRepository
from trading_system.data.toss_http import TossClient, TossCredentials, TossHttpError
from trading_system.data.toss_provider import TossDataProvider
from trading_system.data.types import KST, DataCanceled, DataError, DataRow, DataSet, DateSpan
from trading_system.data.universe_files import UniverseStore, atomic_json
from trading_system.domain.market import Instrument, Market
from trading_system.domain.universe import UniverseSnapshot
from trading_system.infrastructure.settings import Settings

SIGNAL_TIME = time(21)


def now_kst() -> datetime:
    return datetime.now(KST)


def captured_repository(root: Path) -> ParquetRepository:
    return ParquetRepository(root / "close-capture")


def eligible(batches: Iterable[list[DataRow]], cutoff: datetime) -> list[DataRow]:
    rows = []
    for batch in batches:
        for row in batch:
            received, available = row["collected_at"], row["available_at"]
            if (
                isinstance(received, datetime)
                and isinstance(available, datetime)
                and max(received, available) < cutoff
            ):
                rows.append(row)
    return rows


def capture_instruments(
    store: UniverseStore, day: date, recent: Iterable[date]
) -> tuple[dict[str, Instrument], list[UniverseSnapshot]]:
    current = day.replace(day=1)
    months = [current, *sorted({d.replace(day=1) for d in recent} - {current}, reverse=True)]
    prior = (month for month in store.months() if month < current)
    if len(months) == 1:
        latest = next(prior, None)
        if latest is not None:
            months.append(latest)
    members: dict[str, Instrument] = {}
    snapshots = []
    for month in months:
        snapshot = store.load(month) or store.load(month, preliminary=True)
        if snapshot is None or snapshot.cutoff >= day:
            continue
        snapshots.append(snapshot)
        for row in snapshot.rows:
            if row.included and row.symbol not in members:
                members[row.symbol] = Instrument(row.symbol, row.market, row.name, row.status)
    return members, snapshots


def capture_indexes(
    repo: ParquetRepository,
    provider: TossDataProvider,
    day: date,
    lookback: int,
    cutoff: datetime,
    stop: Event,
) -> set[date]:
    span = DateSpan(day - timedelta(days=lookback), day)
    for market in Market:
        saved = repo.sessions(DataSet.BENCHMARK, market.value)
        rows = eligible(provider.benchmark(market, span, stop), cutoff)
        fresh = {
            session: row
            for row in rows
            if type(session := row["session"]) is date and session not in saved
        }
        repo.upsert(DataSet.BENCHMARK, market.value, list(fresh.values()))
    return set.intersection(*(repo.sessions(DataSet.BENCHMARK, m.value) for m in Market))


def capture_close(
    settings: Settings,
    provider: TossDataProvider,
    *,
    clock: Callable[[], datetime],
) -> dict[str, object]:
    now = clock().astimezone(KST)
    day = now.date()
    cutoff = datetime.combine(day, SIGNAL_TIME, KST)
    if day.weekday() >= 5:
        return {"outcome": "scheduled-market-closed", "session": day}
    if not datetime.combine(day, CLOSE_CAPTURE_START, KST) <= now < cutoff:
        return {"outcome": "outside-capture-window", "session": day}
    repo = captured_repository(settings.data_root)
    store = UniverseStore(settings.data_root / "universe")
    stop = Event()
    timer = Timer((cutoff - now).total_seconds(), stop.set)
    timer.daemon = True
    timer.start()
    report: dict[str, object] = {"session": day, "started_at": now, "signal_cutoff": cutoff}
    try:
        with repo.collection_lock():
            return report | collect_before_signal(settings, repo, store, provider, stop, cutoff)
    finally:
        timer.cancel()


def collect_before_signal(
    settings: Settings,
    repo: ParquetRepository,
    store: UniverseStore,
    provider: TossDataProvider,
    stop: Event,
    cutoff: datetime,
) -> dict[str, object]:
    day = cutoff.date()
    horizon = max(settings.strategy.horizons)
    try:
        sessions = capture_indexes(repo, provider, day, max(30, (horizon + 2) * 3), cutoff, stop)
    except DataCanceled:
        return {"outcome": "deadline", "error": "21시 전에 지수 관측을 끝내지 못했습니다."}
    if day not in sessions:
        return {"outcome": "today-benchmark-unavailable"}
    previous_sessions = sorted(d for d in sessions if d < day)[-(horizon + 1) :]
    members, snapshots = capture_instruments(store, day, previous_sessions)
    if not members:
        return {"outcome": "universe-unavailable", "benchmarks": 2}

    report: dict[str, object] = {
        "benchmarks": 2,
        "symbols": len(members),
        "capture_universes": [
            {"month": snapshot.month, "preliminary": snapshot.preliminary} for snapshot in snapshots
        ],
    }
    errors: list[str] = []
    coverage = {}
    for dataset in (DataSet.RAW_PRICE, DataSet.FLOW):
        saved = 0
        for symbol, instrument in members.items():
            if day in repo.sessions(dataset, symbol):
                saved += 1
                continue
            if stop.is_set():
                continue
            try:
                rows = eligible(
                    provider.fetch(instrument, dataset, DateSpan(day, day), stop), cutoff
                )
                if rows:
                    repo.upsert(dataset, symbol, rows)
                    saved += 1
            except DataCanceled:
                continue
            except DataError as error:
                if isinstance(error, TossHttpError) and error.status in (401, 403):
                    raise
                if len(errors) < 30:
                    errors.append(f"{symbol} · {dataset.value} · {error}")
        coverage[dataset.value] = saved
    report["coverage"] = coverage
    report["errors"] = errors
    complete = all(n == len(members) for n in coverage.values())
    return report | {"outcome": "captured" if complete else "partial-capture"}


def scheduled_capture(settings: Settings, credentials: TossCredentials) -> dict[str, object]:
    repo = captured_repository(settings.data_root)
    provider = TossDataProvider(TossClient(credentials), repo.archive)
    report = capture_close(settings, provider, clock=now_kst)
    if report["outcome"] != "outside-capture-window":
        atomic_json(
            settings.data_root / "operations/close-capture" / f"{report['session']}.json", report
        )
    return report


def refresh_close_universe(
    settings: Settings, key: str, credentials: TossCredentials
) -> dict[str, object]:
    now = now_kst()
    day = now.date()
    month = day.replace(day=1)
    root = settings.data_root
    store = UniverseStore(root / "universe")
    checked: dict[str, str] = {}
    refresh = UniverseRefresh(store, settings.universe)
    for saved in (m for m in store.months() if m <= month):
        if store.load(saved) is not None:
            continue
        candidate = store.load(saved, preliminary=True)
        if candidate is None:
            continue
        status_file = root / "research_inputs" / f"status-{candidate.cutoff}.csv"
        if status_file.is_file():
            result = refresh.collect(saved, key, status_file.read_bytes(), public=True)
            checked[saved.isoformat()] = "preliminary" if result.preliminary else "verified"
    notes: dict[str, object] = {"month": month, "status_files_checked": checked}
    if store.load(month) is not None:
        return notes | {"outcome": "verified-universe-ready"}
    preview = store.load(month, preliminary=True)
    if preview is None:
        # On a new month wait for a current market day, so the portal has released its T+1 data.
        if day.weekday() >= 5 or now.time() < time(17):
            return notes | {"outcome": "waiting-for-current-market-day"}
        provider = TossDataProvider(TossClient(credentials), lambda *_: None)
        span = DateSpan(day, day)
        if not all(any(provider.benchmark(m, span, Event())) for m in Market):
            return notes | {"outcome": "waiting-for-current-market-day"}
    else:
        return notes | {"outcome": "waiting-for-trading-status", "cutoff": preview.cutoff}
    snapshot = refresh.collect(month, key, None, public=True)
    return notes | {
        "outcome": "preview-universe-ready" if snapshot.preliminary else "verified-universe-ready",
        "cutoff": snapshot.cutoff,
    }


def prepare_captured_training(settings: Settings, as_of: datetime) -> dict[str, object]:
    root = settings.data_root
    repo = captured_repository(root)
    day = as_of.astimezone(KST).date()
    store = UniverseStore(root / "universe")
    history = sorted((root / "operations/close-capture").glob("????-??-??.json"))
    if not history or not repo.keys(DataSet.RAW_PRICE):
        return {"outcome": "waiting-for-capture", "training": False}
    start = date.fromisoformat(history[0].stem)
    with repo.collection_lock():
        kospi, kosdaq = (repo.sessions(DataSet.BENCHMARK, m.value) for m in Market)
        if kospi != kosdaq:
            return {"outcome": "waiting-for-benchmark-coverage", "training": False}
        days = sorted(d for d in kospi if start <= d <= day)
        if not days:
            return {"outcome": "waiting-for-capture", "training": False}
        months = {d.replace(day=1) for d in days}
        verified = {m for m in months if store.load(m) is not None}
        if not verified:
            return {"outcome": "waiting-for-verified-universe", "training": False}
        service = ResearchService(root, repo)
        request = ResearchRequest(
            "",
            DateSpan(days[0], days[-1]),
            DataSet.RAW_PRICE,
            settings.strategy.horizons,
            ("price", "volatility", "flow"),
            SIGNAL_TIME,
            as_of,
            preview=False,
            verified_universe=True,
        )
        result = service.calculate(request)
        return publish_mature_training(root, service, request, result)


def publish_mature_training(
    root: Path, service: ResearchService, request: ResearchRequest, result: ResearchResult
) -> dict[str, object]:
    expected = set(request.horizons)
    horizons: dict[tuple[str, date], set[int]] = {}
    for label in result.labels:
        horizons.setdefault((label.symbol, label.signal_session), set()).add(label.horizon)
    features = [
        row for row in result.features if horizons.get((row.symbol, row.session)) == expected
    ]
    if not features:
        return {
            "outcome": "waiting-for-mature-labels",
            "training": False,
            "features": len(result.features),
        }
    keys = {(row.symbol, row.session) for row in features}
    labels = [row for row in result.labels if (row.symbol, row.signal_session) in keys]
    stamp = sha256(repr((request.horizons, features, labels)).encode("utf-8")).hexdigest()
    marker = root / "operations/close-training-bundle.json"
    previous = read_json(marker) if marker.is_file() else {}
    previous_bundle = previous.get("bundle")
    report: dict[str, object] = {
        "training": True,
        "features": len(features),
        "labels": len(labels),
        "fingerprint": stamp,
    }
    if (
        previous.get("fingerprint") == stamp
        and isinstance(previous_bundle, str)
        and (Path(previous_bundle) / "manifest.json").is_file()
    ):
        return report | {"outcome": "training-unchanged", "bundle": previous_bundle}
    bundle = service.save(
        ResearchResult(features, labels, result.coverage, result.members, True), request
    )
    atomic_json(marker, report | {"bundle": bundle})
    return report | {"outcome": "training-published", "bundle": bundle}
