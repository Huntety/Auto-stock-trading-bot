# 국내 주식 자동매매 시스템

KOSPI·KOSDAQ 현물 스윙 전략 개발을 위한 Python 3.12 프로젝트입니다.
현재 Phase 0에서 설정 검사 및 모드별 로컬 상태 초기화를 실행할 수 있습니다.
대시보드는 Phase 1, 토스증권 데이터 연결은 Phase 2, 실전 주문 연결은 Phase 9 범위입니다.

## Windows에서 확인

PowerShell에서 프로젝트 폴더로 이동합니다.

```powershell
cd "$env:USERPROFILE\Desktop\python-venv\stock-trading-system"
.\.venv\Scripts\python.exe --version
.\.venv\Scripts\python.exe main.py check
.\.venv\Scripts\python.exe main.py init-state
```

기본 모드는 `BACKTEST`입니다. `check`는 신호 예측 기간, 보유 기간과 상태 파일 경로를 출력합니다.
`init-state`가 만드는 SQLite 파일에는 실행 모드와 스키마 버전만 기록됩니다.
`PAPER`를 확인하려면 `configs/config.yaml`을 같은 폴더의 `config.local.yaml`에 복사해
모드를 바꾸고 `main.py --config configs/config.local.yaml init-state`를 실행하세요.
모의와 백테스트의 상태 파일은 각각 `data/paper/state.sqlite3`과
`data/backtest/state.sqlite3`입니다.

## 설치 재현 및 검사

Python 3.12와 uv 0.14.0을 사용합니다. 작업 PC의 프로젝트 전용 uv는
`.tools\bin\uv.exe`에 있습니다. 새 체크아웃에서는 설치된 `uv`를 사용합니다.

```powershell
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy
uv run --locked pytest
```

이 PC에서 프로젝트 전용 uv로 환경을 다시 구성할 때는 현재 PowerShell에서 다음 두 경로를
지정하고 위 명령의 `uv`를 `.\.tools\bin\uv.exe`로 바꾸세요.

```powershell
$env:UV_PYTHON_INSTALL_DIR = Join-Path (Get-Location) '.python'
$env:UV_CACHE_DIR = Join-Path (Get-Location) '.uv-cache'
```

GitHub Actions는 Windows와 Ubuntu에서 같은 검사를 실행하도록 구성했습니다.
[아키텍처](ARCHITECTURE.md) · [단계별 로드맵](ROADMAP.md) · [변경 기록](CHANGELOG.md)

## 단계별 README

- [Phase 0 · 프로젝트 초기화](docs/phase-00/README.md)

각 단계의 구현, 테스트 결과와 확인 방법은 해당 단계의 README에 추가합니다.
