# Phase 2 · 토스증권 시장 데이터 수집

## EXE에서 사용하기

1. 토스증권 WTS의 **설정 → Open API**에서 API 키를 발급하고 이 PC에서 API 호출에
   사용할 공인 IP를 허용 목록에 등록합니다. [공식 연동 가이드](https://developers.tossinvest.com/)
2. 프로젝트의 `.env.example`을 프로젝트 루트의 `.env`로 복사한 뒤
   `TOSS_CLIENT_ID`와 `TOSS_CLIENT_SECRET`을 채웁니다. GitHub에서 EXE만 받은 경우
   `AutoStock.exe` 옆에 `.env`를 만듭니다. 같은 이름의 환경변수가 파일보다 우선합니다.
3. `dist/AutoStock.exe`를 더블클릭하고 **데이터 관리 → 토스증권**을 엽니다.
4. 종목코드와 날짜를 입력하고 수집 항목을 선택합니다. 첫 실행은 종목 하나와 짧은 날짜
   구간으로 연결을 확인할 수 있습니다. **보통주 목록 갱신**을 하면 저장된 시장 목록 전체를
   수집 대상으로 선택할 수 있습니다.
5. **수집 시작** 후 진행률과 오류를 확인합니다. 완료 후 아래의 **저장된 데이터**에서
   원주가·수정주가·수급·기준정보를 선택해 표와 차트를 확인합니다.

## 연결 기능과 공식 근거

| 기능 | 공식 API |
| --- | --- |
| OAuth2 Client Credentials, 메모리 토큰 재사용 | [인증](https://developers.tossinvest.com/docs/auth) |
| KOSPI·KOSDAQ 보통주 목록과 종목 기본 정보 | [종목 정보](https://developers.tossinvest.com/docs/stock-info) |
| 종목별 원주가·수정주가 일봉 및 거래량 | [시장 데이터](https://developers.tossinvest.com/docs/market-data) |
| 개인·외국인·기관·기타법인 매수·매도·순매수 주식 수 | [투자자별 매매동향](https://developers.tossinvest.com/docs/stock-info) |

원주가와 수정주가는 별도 수집 항목입니다. 일봉 응답의 캔들 날짜는 거래일로 사용하며,
수집 당시 사용 가능했다는 사실만 기록합니다. 수급 데이터의 공급자 갱신 시각과 실제 수집
시각은 별도로 보존합니다. 공급자가 제공하지 않는 일봉 거래대금이나 수급 거래대금은
계산해 채우지 않습니다. 미확정 가능성이 있는 당일 값은 조회 구간에서 제외합니다.

정제 데이터는 기본 `data/toss/processed`에 저장되고, 토스 응답 페이지는
`data/toss/raw`에 보존됩니다. DuckDB가 Parquet을 분석합니다. 수집 중단 후 동일한 조건으로
시작하면 완료 이력이 있는 구간은 건너뛰고, 남은 구간은 키 기준으로 중복 없이 갱신합니다.
최근 수급은 후속 반영을 위해 다시 조회하고, 장기 수정주가가 바뀐 경우 **저장된 구간도
다시 조회**를 사용합니다. 작업이 끝나더라도 수집 구간의 거래일이 모두 존재한다는 뜻은
아닙니다. 공급 범위와 실제 행을 저장 화면에서 확인할 수 있습니다.

키·토큰과 실제 응답은 GitHub에 포함하지 않습니다. 토스증권 시세는 이용자 본인의 매매
목적으로 로컬에서 조회합니다. [토스증권 오픈 API 서비스 이용 약관](https://home.tossinvest.com/ko/terms/v2?id=752)

## 검증과 범위

공식 시세 주소에 인증정보 없이 연결해 HTTP 401을 확인했습니다. pytest 40개와 Ruff·mypy를
통과했습니다. 공식 응답 구조에 맞춘 테스트 데이터로 토큰 발급 요청, 페이지 연결,
정제·중복 제거, 구간 재실행, 저장 자료 조회,
자격증명 누락 및 오류 경로를 검사합니다. 발급받은 키를 통한 실제 데이터 응답은 이 설치에서
별도로 확인해야 합니다.

이번 단계의 연결 화면은 국내 종목 정보·일봉·투자자별 거래량을 대상으로 합니다.
시장지수, 장 캘린더, 거시경제, 상장폐지 이력 보강과 공매도 등 별도 수급 엔드포인트는
현재 수집 화면 범위에 포함되어 있지 않습니다. 실제 계좌 연결과 주문은 비활성입니다.

## 빌드와 다음 단계

```powershell
uv sync --locked --group desktop
uv run --locked --group desktop python -m PyInstaller --noconfirm AutoStock.spec
```

GitHub의 성공한 [Actions 실행](https://github.com/Huntety/Auto-stock-trading-bot/actions/workflows/ci.yml)에서
`AutoStock-Windows-x64` 아티팩트를 내려받을 수 있습니다. 다음 단계는 승인 후 월별 유니버스와
편입·제외 기준 검증을 연결합니다.
