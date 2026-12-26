# 국내 주식 자동매매 시스템

KOSPI·KOSDAQ 현물 스윙 전략 개발을 위한 Python 3.12 프로젝트입니다.
Windows 앱은 토스증권 일봉·수급·지수 수집과 KRX 거래대금 기준 월별 유니버스를 제공합니다.
**특징 분석**에서 시계열 특징과 절대·초과 수익률 및 순위 라벨을 확인할 수 있습니다.
**모델 학습**에서 시점 검증 자료로 LightGBM과 시장 국면 모델을 학습하고,
**예측 모니터**에서 모델 버전을 선택해 결과를 저장할 수 있습니다.
**백테스트**에서 일봉으로 다음 시가 체결을 재생하고 거래비용과 리스크 제한을 확인할 수 있습니다.
**검증·비교**에서 워크포워드, Purged CV와 최종 홀드아웃으로 모델·벤치마크를 비교합니다.
**모의투자**에서 가상 주문과 체결을 관리하고, 재시작 후 잔고와 미체결 주문을 이어서 볼 수 있습니다.
**토스증권 자동 모의투자**는 등록한 지정가 조건을 장중 최신 호가로 감시해 가상 주문을 실행합니다.
**실전 거래**에서 토스증권 계좌·잔고·주문 상태를 조회하고, 주문 이벤트와 비상 중지를 확인할 수 있습니다.
**검증·비교**의 고급 실험에서 LSTM·Transformer·Gaussian HMM과 PPO-Clip을 기준 모델과 비교할 수 있습니다.
**대시보드**는 토스증권과 공공데이터포털의 실제 종목 일봉, 토스증권 KOSPI·KOSDAQ 지수,
월별 유니버스 거래대금과 자동 수집 상태를 표시합니다. 선택한 종목의 토스증권 호가도 조회할 수 있습니다.

## Windows 앱 실행

프로젝트 폴더의 `dist/AutoStock.exe`를 더블클릭하면 별도 창으로 열립니다.
GitHub에서는 [최신 Actions 실행](https://github.com/Huntety/Auto-stock-trading-bot/actions/workflows/ci.yml)의
`AutoStock-Windows-x64` 아티팩트를 내려받고 압축을 푼 뒤 실행할 수 있습니다.
Windows x64와 Microsoft Edge WebView2 런타임이 필요합니다.

API 키를 로컬 `.env`에 넣고 앱에서 **데이터 관리 → 토스증권**을 선택합니다.
키 등록, 허용 IP와 저장 경로는 [Phase 2 README](docs/phase-02/README.md)를 확인하세요.
**종목 유니버스**에서 공공데이터포털 API 또는 자료 ZIP으로 월별 결과를 만들고 편입·제외 사유를 봅니다.
[Phase 3 README](docs/phase-03/README.md)에 KRX 설정 및 입력 형식이 있습니다.
[Phase 11 README](docs/phase-11/README.md)에서 실제 자료 준비와 토스 호가 모의투자 검증을 확인할 수 있습니다.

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
- [Phase 3 · 거래대금 기준 월별 유니버스](docs/phase-03/README.md)
- [Phase 4 · 특징과 학습용 라벨](docs/phase-04/README.md)
- [Phase 5 · 모델 학습과 예측](docs/phase-05/README.md)
- [Phase 6 · 이벤트 백테스트와 리스크](docs/phase-06/README.md)
- [Phase 7 · 워크포워드, Purged CV와 모델 비교](docs/phase-07/README.md)
- [Phase 8 · PaperBroker와 모의투자](docs/phase-08/README.md)
- [Phase 9 · 실전 연동과 주문 상태 복구](docs/phase-09/README.md)
- [Phase 10 · 수집 최적화와 고급 모델 비교](docs/phase-10/README.md)
- [Phase 11 · 실제 데이터 준비와 토스 모의투자 검증](docs/phase-11/README.md)

각 단계의 구현, 테스트 결과와 확인 방법은 해당 단계의 README에 추가합니다.
