from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta
from enum import StrEnum
from threading import Event, Lock, Thread
from typing import TypedDict, Unpack

from trading_system.data.repository import ParquetRepository
from trading_system.data.toss_http import (
    TossClient,
    TossCredentials,
    TossHttpError,
    Transport,
    https_request,
)
from trading_system.data.toss_provider import TossDataProvider
from trading_system.data.types import (
    KST,
    DataCanceled,
    DataError,
    DataRow,
    DataSet,
    DateSpan,
    kr_symbol,
)
from trading_system.domain.market import Instrument, Market, TradingStatus

PARQUET_BATCH_ROWS = 512
CLOSE_CAPTURE_START = time(20, 30)


def check_capture_span(span: DateSpan, now: datetime, capture_close: bool) -> None:
    today = now.date()
    if capture_close:
        if span.start != today or span.end != today or now.time() < CLOSE_CAPTURE_START:
            raise DataError("당일 마감 관측은 KST 20:30 이후에 오늘 하루를 지정해야 합니다.")
    elif span.end >= today:
        raise DataError("수집 종료일은 어제 이전으로 설정하세요.")


class CollectionStatus(StrEnum):
    IDLE = "대기"
    RUNNING = "수집 중"
    STOPPED = "중지"
    DONE = "완료"
    FAILED = "오류 발생"


@dataclass(frozen=True, slots=True)
class CollectionRequest:
    symbols: tuple[str, ...]
    datasets: tuple[DataSet, ...]
    span: DateSpan
    refresh: bool


@dataclass(frozen=True, slots=True)
class CollectionProgress:
    status: CollectionStatus = CollectionStatus.IDLE
    done: int = 0
    total: int = 0
    rows: int = 0
    current: str = ""
    errors: tuple[str, ...] = ()


class ProgressUpdate(TypedDict, total=False):
    status: CollectionStatus
    done: int
    rows: int
    current: str
    errors: tuple[str, ...]


class Collector:
    def __init__(self, repository: ParquetRepository, transport: Transport = https_request) -> None:
        self.repository = repository
        self._transport = transport
        self._gate = Lock()
        self._stop = Event()
        self._progress = CollectionProgress()
        self._credentials: TossCredentials | None = None
        self._client: TossClient | None = None

    def status(self) -> CollectionProgress:
        with self._gate:
            return self._progress

    def stop(self) -> None:
        with self._gate:
            self._stop.set()

    def _update(self, **fields: Unpack[ProgressUpdate]) -> None:
        with self._gate:
            self._progress = replace(self._progress, **fields)

    def start(
        self,
        credentials: TossCredentials,
        *,
        request: CollectionRequest | None = None,
        market: Market | None = None,
        benchmark: DateSpan | None = None,
        capture_close: bool = False,
    ) -> bool:
        if sum(item is not None for item in (market, request, benchmark)) != 1:
            raise DataError("종목 목록, 지수 또는 시계열 중 하나를 선택하세요.")
        now = datetime.now(KST)
        if benchmark is not None:
            check_capture_span(benchmark, now, capture_close)
        if capture_close and market is not None:
            raise DataError("당일 마감 관측에는 종목 시계열 또는 지수를 선택하세요.")
        if request is not None:
            symbols = tuple(dict.fromkeys(kr_symbol(value) for value in request.symbols))
            if not symbols or not request.datasets:
                raise DataError("종목코드와 수집할 데이터를 선택하세요.")
            if not set(request.datasets) <= {
                DataSet.RAW_PRICE,
                DataSet.ADJUSTED_PRICE,
                DataSet.FLOW,
            }:
                raise DataError("유효한 시계열만 선택하세요.")
            check_capture_span(request.span, now, capture_close)
            request = replace(
                request,
                symbols=symbols,
                datasets=tuple(dict.fromkeys(request.datasets)),
                refresh=request.refresh or capture_close,
            )
        with self._gate:
            if self._progress.status is CollectionStatus.RUNNING:
                return False
            self._stop = Event()
            total = len(request.symbols) * len(request.datasets) if request else 1
            if benchmark is not None:
                total = len(Market)
            self._progress = CollectionProgress(status=CollectionStatus.RUNNING, total=total)
            if credentials != self._credentials or self._client is None:
                self._credentials = credentials
                self._client = TossClient(credentials, self._transport)
            provider = TossDataProvider(self._client, self.repository.archive)
            Thread(
                target=self._run,
                args=(provider, request, market, benchmark, capture_close),
                daemon=True,
            ).start()
        return True

    def _check_stop(self) -> None:
        if self._stop.is_set():
            raise DataCanceled("수집을 중지했습니다.")

    def _instrument(self, provider: TossDataProvider, symbol: str) -> Instrument:
        snapshot = self.repository.preview(DataSet.DETAILS, symbol, 1)
        if snapshot and snapshot[0]["session"] == datetime.now(KST).date():
            entry = snapshot[0]
            return Instrument(
                symbol,
                Market(str(entry["market"])),
                str(entry["name"]),
                TradingStatus(str(entry["status"])),
            )
        instrument, details = provider.details(symbol, self._stop)
        self.repository.upsert(DataSet.DETAILS, symbol, [details])
        return instrument

    def _collect(self, provider: TossDataProvider, request: CollectionRequest) -> None:
        for symbol in request.symbols:
            instrument = None
            for dataset in request.datasets:
                self._check_stop()
                self._update(current=f"{symbol} · {dataset.value}")
                try:
                    spans = (
                        [request.span]
                        if request.refresh
                        else self.repository.missing(dataset, symbol, request.span)
                    )
                    if spans and instrument is None:
                        instrument = self._instrument(provider, symbol)
                    for span in spans:
                        assert instrument is not None
                        found = self._write_pages(
                            dataset, symbol, provider.fetch(instrument, dataset, span, self._stop)
                        )
                        self._check_stop()
                        if found:
                            end = span.end
                            if dataset is DataSet.FLOW:
                                # Recheck recent sessions because Toss can revise flow data after T.
                                end = min(end, datetime.now(KST).date() - timedelta(days=4))
                            if end >= span.start:
                                self.repository.mark_complete(
                                    dataset, symbol, DateSpan(span.start, end)
                                )
                        else:
                            self._record_error(
                                f"{symbol} · {dataset.value} · {span.start}~{span.end} 응답 행 없음"
                            )
                except DataCanceled:
                    raise
                except DataError as error:
                    if isinstance(error, TossHttpError) and error.status in (401, 403):
                        raise
                    self._record_error(f"{symbol} · {dataset.value} · {error}")
                self._update(done=self.status().done + 1)

    def _write_pages(self, dataset: DataSet, key: str, pages: Iterable[list[DataRow]]) -> bool:
        pending: list[DataRow] = []
        saved = 0

        def flush() -> None:
            nonlocal pending, saved
            if pending:
                batch, pending = pending, []
                self.repository.upsert(dataset, key, batch)
                saved += len(batch)
                self._update(rows=self.status().rows + len(batch))

        try:
            for rows in pages:
                self._check_stop()
                pending.extend(rows)
                if len(pending) >= PARQUET_BATCH_ROWS:
                    flush()
        finally:
            flush()
        return saved > 0

    def _record_error(self, message: str) -> None:
        self._update(errors=(*self.status().errors[-29:], message))

    def _run(
        self,
        provider: TossDataProvider,
        request: CollectionRequest | None,
        market: Market | None,
        benchmark: DateSpan | None,
        capture_close: bool,
    ) -> None:
        final = CollectionStatus.DONE
        try:
            with self.repository.collection_lock():
                if request is not None:
                    self._collect(provider, request)
                elif benchmark is not None:
                    self._collect_benchmarks(provider, benchmark, refresh=capture_close)
                elif market is not None:
                    self._update(current=f"{market.value} · 종목 목록")
                    saved = self.repository.preview(DataSet.MASTER, market.value, 1)
                    if not saved or saved[0]["session"] != datetime.now(KST).date():
                        rows = provider.master(market, self._stop)
                        self._check_stop()
                        if not rows:
                            raise DataError("토스증권이 종목 목록을 반환하지 않았습니다.")
                        self.repository.upsert(DataSet.MASTER, market.value, rows)
                        self._update(rows=len(rows))
                    self._update(done=1)
                if self.status().errors:
                    final = CollectionStatus.FAILED
        except DataCanceled:
            final = CollectionStatus.STOPPED
        except DataError as error:
            self._record_error(str(error))
            final = CollectionStatus.FAILED
        except Exception as error:
            self._record_error(f"저장 또는 수집 처리 오류 ({type(error).__name__}).")
            final = CollectionStatus.FAILED
        self._update(status=final)

    def _collect_benchmarks(
        self, provider: TossDataProvider, request: DateSpan, *, refresh: bool
    ) -> None:
        for market in Market:
            self._check_stop()
            self._update(current=f"{market.value} · 지수 일봉")
            spans = (
                [request]
                if refresh
                else self.repository.missing(DataSet.BENCHMARK, market.value, request)
            )
            for span in spans:
                found = self._write_pages(
                    DataSet.BENCHMARK, market.value, provider.benchmark(market, span, self._stop)
                )
                self._check_stop()
                if found:
                    self.repository.mark_complete(DataSet.BENCHMARK, market.value, span)
                else:
                    self._record_error(f"{market.value} · {span.start}~{span.end} 지수 행 없음")
            self._update(done=self.status().done + 1)
