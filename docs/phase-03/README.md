# Phase 3 · 거래대금 기준 월별 유니버스

## EXE에서 사용하기

1. `dist/AutoStock.exe`를 열고 **종목 유니버스 → 월별 유니버스 생성**을 선택합니다.
2. 적용월을 고릅니다. 2026년 12월을 선택하면 2026년 11월의 마지막 거래일을 기준으로 계산합니다.
3. **공공데이터포털**에서 수집하거나 **자료 ZIP**을 가져옵니다.
   공공데이터포털 인증키는 [Phase 11 README](../phase-11/README.md#공공데이터포털-인증키-발급)에서 설정합니다.
4. **저장된 월별 결과**에서 월, 시장과 결과를 선택합니다. 종목명이나 코드도 검색할 수 있습니다.
   순위, 거래대금 중앙값, 편입·제외 사유와 직전 월 편출을 확인합니다. 직전 달 자료가
   준비된 경우 신규 편입·유지·편출이 나타납니다.

## 선정 기준

- 직전 월 마지막 거래일까지의 KRX 거래일 중 최근 20일의 `ACC_TRDVAL` 중앙값을
  내림차순으로 정렬합니다. 값이 같으면 종목코드 오름차순입니다.
- KOSPI 최대 200개, KOSDAQ 최대 100개입니다. 상장 후 확인된 거래일이 120일 이상이어야 합니다.
- 보통주를 대상으로 합니다. 우선주·ETF·ETN·스팩, 관리종목, 거래정지·정리매매·상장폐지,
  최근 거래대금 누락과 기준일 거래대금 0원은 결과 표에 사유를 표시합니다.
- 기준일 이후에 나온 자료를 순위에 사용하지 않습니다. 과거 기준일의 종목 스냅샷을 사용하므로
  이후 상장폐지된 종목도 당시 상장 목록에 있으면 계산에 포함됩니다.
- 거래 상태가 확인되지 않은 종목이 순위 대상에 있으면 전체 결과에 **예비 결과**를 표시합니다.
  검증 결과와 예비 결과는 각각 `data/universe/verified`, `data/universe/preview`에 저장됩니다.
- 정원, 순위 관측 기간, 최소 상장 거래일은 `configs/config.yaml`의 `universe`에서 바꿀 수 있습니다.

## KRX Open API로 수집

KRX는 2026-12-24에 신규 키 발급을 중단했습니다. 새로 자료를 준비하는 경우 공공데이터포털 또는 **자료 ZIP**을 사용하세요.
[KRX 공식 이전 공지](https://openapi.krx.co.kr/contents/OPP/MAIN/main/index.cmd)

기존 키는 [KRX 이용방법](https://openapi.krx.co.kr/contents/OPP/INFO/OPPINFO003.jsp)과 아래
네 건의 사용 승인을 확인한 뒤, 로컬 `.env`에 `KRX_AUTH_KEY`를 설정합니다. 토스증권 키를
입력한 기존 `.env` 파일에 항목을 추가할 수 있습니다.

- 유가증권·코스닥 일별매매정보 `stk_bydd_trd`, `ksq_bydd_trd`
- 유가증권·코스닥 종목기본정보 `stk_isu_base_info`, `ksq_isu_base_info`

[KRX 주식 API 목록](https://openapi.krx.co.kr/contents/OPP/USES/service/OPPUSES002_S1.cmd)과
[API 이용약관](https://openapi.krx.co.kr/contents/OPP/INFO/OPPINFO002.jsp)을 참고하세요.

첫 생성에는 상장 기간을 확인할 120거래일 수집이 필요합니다. 일별 응답을 로컬에서 재사용하므로
수집 중지 후 재실행하거나 다음 달을 생성할 때 이전 구간을 이어 쓸 수 있습니다.
해당 월의 장 마지막 거래일을 기준으로 역사적 공시를 확인한 상태 CSV를 함께 넣으면
관리·거래정지·정리매매 등 거래 상태를 보완합니다.

`status.csv`의 열은 `as_of,market,symbol,status`입니다. `as_of`는 정확한 선정 기준일입니다.
상태 값은 `ACTIVE`, `WATCHLIST`, `SUSPENDED`, `LIQUIDATION`, `DELISTED`, `UNKNOWN`입니다.
기준일 거래 상태를 확인하지 못한 종목은 빈 상태 파일에서 자동으로 정상 처리되지 않습니다.
[KRX KIND 시장조치](https://kind.krx.co.kr/investwarn/tradinghaltissue.do?method=searchTradingHaltIssueMain)

## 자료 ZIP 형식

정식으로 취득한 KRX 거래일, 일별 종목 거래대금, 해당 기준일의 종목·상태 자료를 표의 열 이름으로
맞춥니다. 각 종목코드는 선행 0을 포함한 6자리 문자열입니다. 시장은 `KOSPI` 또는 `KOSDAQ`,
날짜는 `YYYY-MM-DD`입니다. CSV를 UTF-8 또는 CP949로 저장한 뒤, ZIP 최상위에 세 파일을 넣습니다.

| 파일 | 열 이름 | 범위 |
| --- | --- | --- |
| `sessions.csv` | `session` | 기준일까지 공통 120거래일 이상 |
| `listings.csv` | `as_of,market,symbol,name,listed_at,security,status` | 직전 월 마지막 거래일의 두 시장 종목 |
| `turnover.csv` | `session,market,symbol,turnover_krw` | 기준일 포함 최근 20거래일의 원 단위 값 |

`security`에는 `보통주`, `우선주`, `스팩`, `ETF`, `ETN`, `기타` 중 하나를 사용합니다.
거래대금이 누락된 경우 빈 필드로 둡니다. 시스템이 종가와 거래량으로 대신 추정하지 않습니다.
원본 자료는 [KRX 전종목 시세](https://data.krx.co.kr/contents/MDC/STAT/standard/MDCSTAT015.jsp) 등
보유한 사용권의 범위에서 취득합니다.

## 검증

KRX 공개 샘플에서 두 시장의 일별매매와 종목 기본정보 응답을 확인했습니다. 승인된 KRX 키를
사용한 전체 시장 수집은 이 설치에서 별도로 확인해야 합니다. pytest 48개와 Ruff·mypy 검사를
통과했습니다. 자동 테스트는 시장별 정원, 중앙값과 동점, 상장 기간, 미래 데이터 분리,
편입·제외 및 ZIP 저장·조회 경로를 검사합니다.
Windows EXE는 GitHub의 [Actions](https://github.com/Huntety/Auto-stock-trading-bot/actions/workflows/ci.yml)에서
성공한 실행의 `AutoStock-Windows-x64` 아티팩트로 내려받을 수 있습니다.
