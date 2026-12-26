# Phase 11 · 실제 데이터 준비와 토스 모의투자 검증

## 실제 데이터 확인

| 항목 | 2026-12-26 KST 확인 결과 |
| --- | --- |
| 토스증권 원주가·수급 | 삼성전자(005930)·에코프로비엠(247540) 각각 85거래일을 Parquet에서 확인했습니다. 기간은 2026-08-24~2026-12-24입니다. |
| 특징 미리보기 | 두 종목 각각 12월의 특징 18행과 3·5·10거래일 라벨 33행을 저장했습니다. |
| 12월 검증 유니버스 | 11월 30일 기준 종목·상태와 최근 20거래일의 양 시장 거래대금 원본이 필요합니다. 받은 Excel에는 KRX 화면 메뉴 목록이 들어 있습니다. |
| 학습용 Parquet | 검증 유니버스와 신호 시점 전에 관측한 가격이 필요합니다. 이번 결과는 미리보기에서 확인할 수 있습니다. |
| 토스 공식 호가 | 삼성전자 최신 응답은 12월 24일 20:00 KST 호가였습니다. 토요일 현재 시각으로 모의 시장가 주문을 냈을 때 호가 유효 시간 60초를 넘겨 거절됐습니다. |
| 동일 호가 재생 | 분리된 계좌에서 2주 매수와 1주 매도가 체결됐습니다. 별도로 실행한 EXE에서 현금 9,814,206원, 보유 1주, 체결 2건을 복구하고 체결 원장과 대조했습니다. 장중 최신 호가 체결은 미검증입니다. |

검사 계좌는 가상 현금 1,000만 원에서 시작해 설정 파일의 수수료·세금·슬리피지를 적용합니다.
토스 연결은 종목과 호가를 조회합니다. 검사 계좌와 보고서는 로컬 `data/operations`에 저장합니다.

## KRX Open API 키 없이 월별 유니버스 만들기

KRX는 2026-12-24 20:00에 신규 키 발급을 중단했습니다. 기존 Open API는 2027년 1분기
종료 예정입니다. EXE의 **종목 유니버스 → 월별 유니버스 생성 → 자료 ZIP**에서 원본을
정리한 ZIP을 가져올 수 있습니다. [KRX 공식 이전 공지](https://openapi.krx.co.kr/contents/OPP/MAIN/main/index.cmd)

공공데이터포털은 키와 서비스별 활용 승인을 받아 주식 시세·상장 자료를 조회하는 대체 출처입니다.
금융위원회 시세 자료의 거래대금과 기준일 종목 자료를 사용합니다. 상장일·종목 유형과
당시 관리종목·거래정지·정리매매 상태를 별도 원본에서 확인해 보완합니다. 현재 EXE에서는
확보한 자료를 세 CSV로 구성한 ZIP을 가져옵니다.
[금융위원회 주식시세정보](https://www.data.go.kr/data/15094808/openapi.do) ·
[금융위원회 KRX 상장종목정보](https://www.data.go.kr/data/15094775/openapi.do) ·
[KRX KIND 시장조치](https://kind.krx.co.kr/investwarn/tradinghaltissue.do?method=searchTradingHaltIssueMain)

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
    '--report', 'data/operations/readiness-2026-12.json'
)
```

한 달을 지정할 때 `--universe-zip`으로 ZIP 가져오기도 함께 실행할 수 있습니다.
`--preview-symbol 005930`을 넣으면 한 종목의 실제 자료를 미리보기로 저장합니다.
특징은 가격 추세·변동성·수급을 사용하며 기본 신호는 21:00 KST입니다.
`--signal-time HH:MM`으로 신호 시각을 지정할 수 있습니다.
검증 기간의 모든 월에 유니버스가 있고, 3·5·10일별로 같은 종목과 날짜의 특징·라벨이
짝을 이룰 때 학습용 자료를 저장합니다. 자료가 부족하면 보고서에 이유를 기록하고 종료 코드 2를 반환합니다.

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
