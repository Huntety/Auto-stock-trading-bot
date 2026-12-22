from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import StrEnum
from time import monotonic


class JobKind(StrEnum):
    COLLECTION = "collection"
    TRAINING = "training"
    BACKTEST = "backtest"


class JobStatus(StrEnum):
    IDLE = "대기"
    RUNNING = "진행 중"
    COMPLETED = "완료"
    CANCELED = "중지"


@dataclass(frozen=True, slots=True)
class TrainingInputs:
    model: str
    window: str


@dataclass(frozen=True, slots=True)
class BacktestInputs:
    strategy: str
    sessions: int
    initial_cash: int
    commission_bps: int


@dataclass(frozen=True, slots=True)
class JobState:
    status: JobStatus = JobStatus.IDLE
    progress: int = 0
    started_at: float = 0
    inputs: BacktestInputs | TrainingInputs | None = None


class DemoJobs:
    """Clock-based sample progress for one dashboard session."""

    def __init__(self, clock: Callable[[], float] = monotonic, duration: float = 4.0) -> None:
        self._clock = clock
        self._duration = duration
        self._jobs: dict[JobKind, JobState] = {}

    def get(self, kind: JobKind) -> JobState:
        job = self._jobs.get(kind, JobState())
        if job.status is JobStatus.RUNNING:
            progress = min(100, int((self._clock() - job.started_at) / self._duration * 100))
            status = JobStatus.COMPLETED if progress == 100 else JobStatus.RUNNING
            job = replace(job, status=status, progress=progress)
            self._jobs[kind] = job
        return job

    def start(self, kind: JobKind, inputs: BacktestInputs | TrainingInputs | None = None) -> bool:
        if self.get(kind).status is JobStatus.RUNNING:
            return False
        self._jobs[kind] = JobState(JobStatus.RUNNING, started_at=self._clock(), inputs=inputs)
        return True

    def stop(self, kind: JobKind) -> None:
        job = self.get(kind)
        if job.status is JobStatus.RUNNING:
            self._jobs[kind] = replace(job, status=JobStatus.CANCELED)
