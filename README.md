# 국내 주식 자동매매 시스템

KOSPI·KOSDAQ 현물 스윙 전략 개발을 위한 Python 3.12 프로젝트입니다.
현재 Phase 2의 Windows 앱에는 토스증권 종목 정보·일봉·투자자별 수급 수집이 연결되어 있습니다.
데이터 관리에서 수집한 자료를 열 수 있고, 다른 거래 및 전략 화면에는 Mock 예시가 표시됩니다.

## Windows 앱 실행

프로젝트 폴더의 `dist/AutoStock.exe`를 더블클릭하면 별도 창으로 열립니다.
GitHub에서는 [최신 Actions 실행](https://github.com/Huntety/Auto-stock-trading-bot/actions/workflows/ci.yml)의
`AutoStock-Windows-x64` 아티팩트를 내려받고 압축을 푼 뒤 실행할 수 있습니다.
Windows x64와 Microsoft Edge WebView2 런타임이 필요합니다.

API 키를 로컬 `.env`에 넣고 앱에서 **데이터 관리 → 토스증권**을 선택합니다.
키 등록, 허용 IP와 저장 경로는 [Phase 2 README](docs/phase-02/README.md)를 확인하세요.

## Phase 0 CLI 확인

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
- [Phase 1 · 대시보드와 Windows 실행 파일](docs/phase-01/README.md)
- [Phase 2 · 토스증권 시장 데이터 수집](docs/phase-02/README.md)

각 단계의 구현, 테스트 결과와 확인 방법은 해당 단계의 README에 추가합니다.
