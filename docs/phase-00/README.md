# Phase 0 · 프로젝트 초기화

## 구현

- 기존 가상환경 안의 `stock-trading-system`에 프로젝트 전용 Python과 `.venv`를 구성했습니다.
- `main.py`와 `application/cli.py`에서 설정 검사와 상태 초기화를 실행합니다.
- `configs/config.yaml`에 기본 모드, 예측 기간, 보유 기간 및 데이터 경로를 설정합니다.
- `domain`에 `Instrument`, `DailyBar`, `FeatureRow`, `ForwardLabel`, `Prediction`,
  `OrderRequest`, `OrderRecord`, `AccountSnapshot` 등 기본 타입을 정의했습니다.
- `interfaces`에 데이터 공급 및 저장, 유니버스, 특징, 라벨, 국면·순위·수익률 모델,
  전략, 배분, 리스크, 브로커, 실행, 백테스트 및 검증 Protocol을 정의했습니다.
- `infrastructure`의 `Settings`와 `initialize_state`로 모드별 SQLite 경로와 상태를 관리합니다.
- `pyproject.toml`, `uv.lock`, `tests/` 및 `.github/workflows/ci.yml`을 추가했습니다.

## 실행 확인

프로젝트 루트의 PowerShell에서 실행합니다.

```powershell
.\.venv\Scripts\python.exe --version
.\.venv\Scripts\python.exe main.py check
.\.venv\Scripts\python.exe main.py init-state
```

`BACKTEST`, 예측 기간 `3, 5, 10`과 보유 기간 `3-10`을 확인합니다.
`init-state` 후 표시된 `data/backtest/state.sqlite3`의 생성 여부를 확인합니다.
`PAPER`로 바꾼 로컬 설정의 경로는 [설치 안내](../../README.md)에 있습니다.

## 검증 및 반영

Windows의 Python 3.12.16에서 의존성 설치를 확인했고, pytest 15개와 Ruff 및 mypy 검사를
통과했습니다. pytest는 설정 오류, 실전 모드 거부, 일봉과 주문 입력, SQLite 모드 격리와
재초기화, CLI 동작을 검사합니다. 커밋 해시는
`git log --oneline -1`, 원격과의 일치 여부는 `git status -sb`에서 확인합니다.

## 다음 단계

승인 후 Phase 1에서 Streamlit 사이드바와 10개 화면을 구성하고, 화면에서
Mock 데이터와 모드를 확인할 수 있도록 연결합니다. Phase 1부터 각 단계의 검증 내역과
실행 방법을 `docs/phase-NN/README.md`에 기록합니다.
