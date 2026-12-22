# Phase 1 · 대시보드와 Windows 실행 파일

## 시작하기

프로젝트 폴더의 `dist/AutoStock.exe`를 더블클릭합니다. 이 실행 파일은 Windows x64와
Microsoft Edge WebView2 런타임에서 실행됩니다. GitHub의 성공한
[Actions 실행](https://github.com/Huntety/Auto-stock-trading-bot/actions/workflows/ci.yml) 하단에서
`AutoStock-Windows-x64`를 내려받을 수 있습니다.

| 화면 | 확인할 항목 |
| --- | --- |
| 대시보드 | 총자산, 현금, 포트폴리오 차트 기간, 보유 종목 및 주문 |
| 데이터 관리 | 시장 필터, 수집 예시 실행과 중지, 가격 및 수급 |
| 종목 유니버스 | 시장별 구성, 신규 편입 및 제외 표시 |
| 특징 분석 | 종목 선택, 특징 추이, 분포와 상관계수 |
| 모델 학습 | 모델과 기간 선택, 진행 표시와 예시 비교 결과 |
| 예측 모니터 | 순위, 3·5·10일 예상 수익률과 신호 사유 |
| 백테스트 | 예시 실행, 벤치마크, 낙폭, 월별 성과 |
| 모의투자 | 가상 계좌, 보유 종목, 체결 상태 필터 |
| 실전 거래 | 연결 대기 및 비활성화된 주문 제어 |
| 시스템 설정 | CLI 설정 조회와 YAML 편집 미리보기 |

수집·학습·백테스트의 진행 상태는 창의 세션에서 예시로 표시됩니다. 실계좌 연결,
실제 주문, 실제 데이터 수집 및 모델 학습은 후속 단계에서 구현합니다.

## 소스에서 실행 및 다시 만들기

프로젝트 루트에서 실행합니다.

```powershell
uv sync --locked --group desktop
uv run --locked --group desktop python -m PyInstaller --noconfirm AutoStock.spec
Start-Process .\dist\AutoStock.exe
```

개발 중 브라우저에서 확인하려면 아래 명령을 사용합니다.

```powershell
.\.venv\Scripts\python.exe -m streamlit run dashboard.py
```

## 검증

Python 3.12에서 pytest 34개로 화면 10개, 시장과 종목 필터, 예시 작업 시작·중지·완료,
실전 거래 비활성화 및 설정 미리보기를 확인합니다. Ruff와 mypy를 함께 실행합니다.
실행 파일의 `--smoke-test <보고서 경로>` 옵션은 WebView2에서 대시보드의 차트와
주문 목록이 렌더링되는지 확인한 뒤 창과 서버를 닫고 결과를 기록합니다.
빌드 및 검사 기록은 GitHub Actions에서 확인할 수 있습니다.

## 다음 단계

승인 후 토스증권 공식 문서에서 데이터 제공 범위를 검증하고 수집 시스템을 연결합니다.
