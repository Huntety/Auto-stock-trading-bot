# Phase 11 · 실제 데이터 준비와 토스 모의투자 검증

## 실제 데이터 확인

| 항목 | 2026-12-26 KST 확인 결과 |
| --- | --- |
| 토스증권 원주가·수급 | 삼성전자(005930)·에코프로비엠(247540) 각각 85거래일을 Parquet에서 확인했습니다. 기간은 2026-08-24~2026-12-24입니다. |
| 특징 미리보기 | 두 종목 각각 12월의 특징 18행과 3·5·10거래일 라벨 33행을 저장했습니다. |
| KOSPI·KOSDAQ 지수 | 각각 160거래일을 Parquet에서 확인했습니다. 기간은 2026-05-04~2026-12-24입니다. |
| 12월 검증 유니버스 | 공공데이터포털 인증키와 11월 30일 기준 시장조치 자료가 필요합니다. 이 PC의 전체 시장 수집은 키 등록 후 확인합니다. |
| 학습용 Parquet | 저장된 두 종목의 12월 일봉 중 당일 21:00 KST까지 관측한 행이 0개입니다. 12월 과거 구간은 미리보기로 확인할 수 있습니다. |
| 토스 공식 호가 | 삼성전자 최신 응답은 12월 24일 20:00 KST 호가였습니다. 토요일 현재 시각으로 모의 시장가 주문을 냈을 때 호가 유효 시간 60초를 넘겨 거절됐습니다. |
| 동일 호가 재생 | 분리된 계좌에서 2주 매수와 1주 매도가 체결됐습니다. 별도로 실행한 EXE에서 현금 9,814,206원, 보유 1주, 체결 2건을 복구하고 체결 원장과 대조했습니다. 장중 최신 호가 체결은 미검증입니다. |

검사 계좌는 가상 현금 1,000만 원에서 시작해 설정 파일의 수수료·세금·슬리피지를 적용합니다.
토스 연결은 종목과 호가를 조회합니다. 검사 계좌와 보고서는 로컬 `data/operations`에 저장합니다.

## 공공데이터포털 인증키 발급

KRX는 2026-12-24 20:00에 신규 키 발급을 중단했습니다. 기존 Open API는 2027년 1분기 종료 예정입니다.
[KRX 공식 이전 공지](https://openapi.krx.co.kr/contents/OPP/MAIN/main/index.cmd)

1. 공공데이터포털에 로그인하고 아래 세 API에서 각각 **활용신청**을 누릅니다.
   - 실제 거래대금과 거래일을 제공하는 [주식시세정보 15094808](https://www.data.go.kr/data/15094808/openapi.do)
   - 기준일 상장 종목과 ISIN을 제공하는 [KRX상장종목정보 15094775](https://www.data.go.kr/data/15094775/openapi.do)
   - 상장일·상장폐지일과 주식 종류를 제공하는 [주식발행정보 15043423](https://www.data.go.kr/data/15043423/openapi.do)
2. **마이페이지 → 데이터 활용 → Open API → 활용신청 현황**에서 각 서비스가 승인됐는지 확인합니다.
3. 서비스 상세의 **일반 인증키(Decoding)**를 프로젝트 폴더의 기존 `.env`에 저장합니다.
   기존 토스 설정 아래에 `DATA_GO_KR_SERVICE_KEY=발급받은_키` 한 줄을 추가합니다.

## 월별 유니버스 생성

EXE의 **종목 유니버스 → 월별 유니버스 생성 → 공공데이터포털**에서 적용월 2026년 12월을 선택합니다.
수집은 기준일까지 양 시장의 120거래일을 확인하고 최근 20거래일의 실제 거래대금 중앙값을 계산합니다.
공공데이터포털의 기본 정보는 기준일의 관리종목·거래정지·정리매매 이력을 포함하지 않습니다.
해당 상태를 확인한 경우 `as_of,market,symbol,status` CSV를 함께 넣습니다.
기준일 정보가 불완전하면 예비 유니버스를 저장합니다.
[KRX KIND 시장조치](https://kind.krx.co.kr/investwarn/tradinghaltissue.do?method=searchTradingHaltIssueMain)

공공데이터포털의 거래대금은 금융위원회 제공 `trPrc`를 사용합니다. 원본은 로컬
`data/universe/public-data-cache`에 날짜별로 저장합니다. 시세 데이터의 기본 제공 시점은
기준일의 다음 영업일 13:00 이후입니다. 기업별 주식발행정보의 자료는 각 페이지의 이용 조건을 따릅니다.

### API 키 없이 자료 ZIP 가져오기

같은 화면의 **자료 ZIP**에서 취득한 원본을 정리한 세 CSV를 가져올 수 있습니다.

- `sessions.csv`에는 기준일을 포함한 공통 거래일 120일 이상을 넣습니다.
- `listings.csv`에는 직전 달 마지막 거래일 현재 두 시장의 종목코드·종목명·상장일·유형과 상태를 넣습니다.
- `turnover.csv`에는 기준일을 포함한 최근 20거래일의 시장별 종목 거래대금(원)을 넣습니다.
- 세부 열 이름과 상태 값은 [Phase 3 README](../phase-03/README.md#자료-zip-형식)를 참고하세요.
  순위 대상의 기준일 상태를 확인할 수 없으면 예비 유니버스로 저장됩니다.

## 학습 자료 준비

월별 유니버스를 만든 뒤 구성 종목의 원주가와 수급, KOSPI·KOSDAQ 지수 일봉을 수집합니다.
KST 20:30 이후 당일 마감 자료를 관측하고 실제 수집 시각 이후로 신호 시각을 지정합니다.
3·5·10거래일 라벨은 각 기간의 청산 일봉이 관측된 뒤 완성됩니다.

프로젝트 폴더에서 다음 PowerShell 명령으로 검증 월, 편입 종목의 수집 범위와 특징·라벨 행을 확인합니다.

```powershell
Start-Process -FilePath .\dist\AutoStock.exe -Wait -ArgumentList @(
    '--operations', 'prepare-data', '--start', '2026-12-01', '--end', '2026-12-24',
    '--public-data', '--status-csv', 'data/research_inputs/status-2026-11-30.csv',
    '--report', 'data/operations/readiness-2026-12.json'
)
```

한 달을 지정할 때 `--public-data`로 수집과 준비를 이어서 실행합니다. 상태 파일이 아직 없으면
`--status-csv`를 생략해 예비 유니버스를 먼저 생성할 수 있습니다. ZIP으로 가져올 때는
`--universe-zip`을 사용합니다. 기존 유니버스를 검사할 때는 가져오기 옵션을 생략합니다.
`--preview-symbol 005930`을 넣으면 한 종목의 실제 자료를 미리보기로 저장합니다.
특징은 가격 추세·변동성·수급을 사용하며 기본 신호는 21:00 KST입니다.
`--signal-time HH:MM`으로 신호 시각을 지정할 수 있습니다.
검증 기간의 모든 월에 유니버스가 있고, 3·5·10일별로 같은 종목과 날짜의 특징·라벨이
짝을 이룰 때 학습용 자료를 저장합니다. 자료가 부족하면 보고서에 이유를 기록하고 종료 코드 2를 반환합니다.
나중에 가져온 일봉은 실제 수집 시각과 함께 보존합니다. 당시 시각에 관측한 원본이 없는 기간은
특징 미리보기에서 확인하고, 정식 학습 표본은 결측된 시점 자료를 확보하거나 이후 거래일부터 쌓습니다.

## EXE에서 호가 검사와 재시작 복구

장중에는 `paper-check`로 최신 호가를 받아 유효 시간 내 가상 매수·매도를 확인합니다.
장외에는 `--replay`를 추가해 토스 응답의 호가 시각으로 가상 체결을 재생합니다.
보고서의 `wall_clock`과 `replay`에서 각각 체결 여부와 복구 결과를 확인합니다.

```powershell
$exe = '.\dist\AutoStock.exe'
$report = 'data/operations/paper-check.json'
Start-Process -FilePath $exe -Wait -ArgumentList @(
    '--operations', 'paper-check', '005930', '--replay', '--report', $report
)
$run = (Get-Content -Raw -Encoding UTF8 $report | ConvertFrom-Json).run_id
Start-Process -FilePath $exe -Wait -ArgumentList @(
    '--operations', 'paper-restore', $run, '--replay',
    '--report', 'data/operations/paper-restore.json'
)
```

재생 계좌를 복구할 때 `paper-restore`에 `--replay`를 지정합니다.
Python에서는 `AutoStock.exe --operations`의 인수를 `python main.py`에 넘길 수 있습니다.
[토스증권 공식 호가 API 규격](https://openapi.tossinvest.com/openapi-docs/latest/openapi.json)

## 과거 거래 상태 자료 받기

**KRX Data → 히스토리컬 데이터 → 주식 → 시장조치내역**에서 KOSPI·KOSDAQ의 시장조치 자료를 조회합니다.
11월 30일 당시 유효했던 관리종목 지정, 매매거래정지, 정리매매, 상장폐지 상태가 필요합니다.
이벤트 내역을 받는 경우 선정 기준일 이전에 시작됐고 당시 지속 중인 조치도 확인할 수 있는 범위를
선택하세요. 상품 상세에서 제공 범위와 샘플을 확인할 수 있으며, KRX의 기간 선택형 자료는 구매형입니다.
[KRX 히스토리컬 데이터](https://data.krx.co.kr/contents/RDC/DATAINFO/sub/historical.jsp)

KIND의 시장조치 화면과 개별 공시로 종목별 지정·해제 시점도 대조할 수 있습니다. 거래정지 현황
화면의 조회일 현재 목록만으로는 2026-11-30 상태 전체를 확인할 수 없습니다.
[KRX KIND 매매거래정지](https://kind.krx.co.kr/investwarn/tradinghaltissue.do?method=searchTradingHaltIssueMain)

검증한 자료를 `as_of,market,symbol,status` 열의 CSV로 변환해
`data/research_inputs/status-2026-11-30.csv`에 저장합니다. `as_of` 값은 `2026-11-30`입니다.
종목코드는 선행 0을 포함한 6자리이고, 상태 값은 `ACTIVE`, `WATCHLIST`, `SUSPENDED`,
`LIQUIDATION`, `DELISTED`, `UNKNOWN`입니다. 상태가 명시적으로 확인된 종목만 정상으로 기록합니다.
예비 순위의 편입 300개와 함께, 상태에 따라 순위에 들어올 수 있는 다른 후보도 확인합니다.
EXE의 공공데이터포털 탭에 CSV를 올리거나, 아래 예약 작업에서 같은 이름의 파일을 읽습니다.

## 매 거래일 마감 관측 자동화

Windows 작업 스케줄러가 별도 창 없이 프로젝트 Python을 실행합니다. PC에서 Windows 로그인과 네트워크가
유지되어야 하며, EXE의 화면을 열어둘 필요는 없습니다.

| KST | 작업 | 결과 |
| --- | --- | --- |
| 18:45 | `AutoStock-CloseUniverse` | 적용월 유니버스를 준비하고 기준일 CSV가 들어온 예비 월을 재검증합니다. |
| 20:30, 20:40, 20:50 | `AutoStock-CloseCapture` | 양 시장의 당일 지수 봉을 확인한 뒤 일봉·수급을 수집합니다. 같은 날 이미 성공한 항목의 중복 수집을 피합니다. |
| 21:10 | `AutoStock-CloseTraining` | 검증된 월별 유니버스와 3·5·10거래일 라벨이 모두 준비된 특징을 정식 학습 묶음으로 저장합니다. |

예약은 평일에 실행되며 당일 지수 봉이 없으면 종목 시계열 수집을 넘기고 다시 확인합니다.
현재 월에 검증 결과가 나오기 전에도 예비 편입 후보의 가격을 확보합니다. 월이 바뀔 때는
청산 라벨 계산에 필요한 최근 월의 편입 종목도 함께 관측합니다.
21:00 KST 전 실제 응답을 받은 일봉·수급은 `data/close-capture`에 보존합니다.
형식과 출처는 기존 토스증권 Parquet와 동일합니다. 지난 지수 일봉은 거래일 누락을 확인하는 데 사용하며
수집 시각이 그대로 남습니다. 수급 확정치가 아직 반영되지 않은 경우 그 시점 응답의 결측을 유지합니다.

검증된 월의 특징과 3·5·10거래일 청산 라벨이 모두 연결되면 EXE의 **모델 학습**에서
`data/research/training`에 생성된 묶음을 선택할 수 있습니다. 동일한 특징·라벨은 중복 저장하지 않습니다.
거래일별 수집 결과는 `data/operations/close-capture`, 각 작업의 최근 결과는 같은 상위 폴더의
`capture-close-latest.json`, `refresh-close-universe-latest.json`, `prepare-close-training-latest.json`에서 확인합니다.

다른 Windows 설치에서 예약 작업을 등록할 때는 Python 환경과 키를 준비한 뒤 프로젝트 폴더에서 실행합니다.

```powershell
.\scripts\register-close-tasks.ps1
```

[토스증권 공식 일봉·수급 API 명세](https://openapi.tossinvest.com/openapi-docs/latest/openapi.json)

## 실제 시장 대시보드

**대시보드 → 종목 시세**에서 저장된 종목과 출처를 선택하면 실제 시가·고가·저가·종가와
거래량을 캔들 차트에서 확인할 수 있습니다. 두 출처에 같은 종목이 있으면 출처를 바꿔 조회합니다.
토스증권 호가는 **토스증권 호가 조회**를 누를 때 읽고, 호가 시각과 최신 여부를 표시합니다.
KOSPI·KOSDAQ 수익률은 두 시장에 공통으로 저장된 거래일의 첫 종가를 기준으로 비교합니다.
**유니버스 거래대금**에는 공공데이터포털의 최근 저장 거래일 기준 편입 종목 상위 5개를 표시합니다.
**자동 수집**에서 마감 관측과 정식 학습 묶음의 최근 실행 상태를 확인할 수 있습니다.
