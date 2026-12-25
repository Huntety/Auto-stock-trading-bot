from dataclasses import dataclass
from datetime import date
from threading import Event, Lock, Thread

from trading_system.application.monthly_universe import MonthlyUniverse
from trading_system.data.krx_universe import KrxClient, KrxUniverseLoader
from trading_system.data.repository import ParquetRepository
from trading_system.data.types import DataError
from trading_system.data.universe_files import UniverseStore, read_bundle
from trading_system.domain.universe import UniversePolicy, UniverseSnapshot


@dataclass(frozen=True, slots=True)
class RefreshStatus:
    running: bool = False
    message: str = ""
    completed: int = 0
    required: int = 1
    error: bool = False


class UniverseRefresh:
    def __init__(self, store: UniverseStore, policy: UniversePolicy) -> None:
        self.store = store
        self.policy = policy
        self._lock = Lock()
        self._stop = Event()
        self._status = RefreshStatus()

    def status(self) -> RefreshStatus:
        with self._lock:
            return self._status

    def import_bundle(self, month: date, data: bytes) -> UniverseSnapshot:
        with ParquetRepository(self.store.root).collection_lock():
            snapshot = MonthlyUniverse(self.policy).build(
                month, read_bundle(data), allow_unverified=True
            )
            self.store.save(snapshot)
        return snapshot

    def start(self, month: date, key: str, risk_csv: bytes | None) -> bool:
        with self._lock:
            if self._status.running:
                return False
            self._stop = Event()
            self._status = RefreshStatus(running=True, message="KRX 거래일 조회 준비")
            Thread(target=self._run, args=(month, key, risk_csv), daemon=True).start()
            return True

    def stop(self) -> None:
        self._stop.set()

    def _run(self, month: date, key: str, risk_csv: bytes | None) -> None:
        client = KrxClient(key)
        try:
            with ParquetRepository(self.store.root).collection_lock():
                loader = KrxUniverseLoader(client.get, self.store.root / "krx-cache", self.policy)
                inputs = loader.load(month, self._stop, risk_csv, self._report)
                if self._stop.is_set():
                    raise DataError("수집을 중지했습니다.")
                snapshot = MonthlyUniverse(self.policy).build(month, inputs, allow_unverified=True)
                self.store.save(snapshot)
                title = "예비 결과" if snapshot.preliminary else "월별 결과"
                result = RefreshStatus(message=f"{month:%Y-%m} {title} 저장 완료", completed=1)
        except (DataError, OSError) as error:
            result = RefreshStatus(message=str(error), error=True)
        except Exception as error:
            result = RefreshStatus(
                message=f"유니버스 수집 중 오류 ({type(error).__name__})", error=True
            )
        finally:
            client.close()
        with self._lock:
            self._status = result

    def _report(self, completed: int, required: int, current: date) -> None:
        with self._lock:
            self._status = RefreshStatus(
                running=True,
                message=f"KRX 거래일 확인 · {current}",
                completed=completed,
                required=required,
            )
