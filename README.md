# ML 기반 한국 주식 자동매매 (한국투자증권 KIS API)

머신러닝(LightGBM 분류+회귀)으로 매매 신호를 생성하고, 워크포워드 백테스트로
검증한 뒤 한국투자증권(KIS) 모의투자 계좌로 자동매매하는 프로젝트입니다.

## 아키텍처

```
data_collector    →  features        →  models              →  backtest / trading
(FinanceDataReader)   (기술지표+타겟)      (분류: 신호판단        (Portfolio 공용,
                                          회귀: 포지션사이징)     엔진은 분리)
```

모든 계층이 추상 베이스 클래스(ABC)로 인터페이스가 고정되어 있어서,
`config/config.yaml` 설정만 바꾸면 시장/모델/브로커를 코드 수정 없이
교체할 수 있습니다. (미국/Alpaca 경로도 코드는 남아있어 `market.target: us`,
`trading.broker: alpaca`로 바꾸면 전환 가능합니다.)

## 설치

```bash
python -m venv venv
source venv/bin/activate  # Windows는 venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env
# .env를 열어서 KIS_APP_KEY / KIS_APP_SECRET / KIS_ACCOUNT_NO 입력
```

### 한국투자증권 API 키 발급 절차
1. 한국투자증권 계좌 개설 (비대면 가능)
2. 한국투자증권 홈페이지 → 트레이딩 → Open API → KIS Developers 서비스 신청
3. 모의투자 계좌 신청 (무료, 즉시 발급) 후 App Key/App Secret 발급
4. `.env`의 `KIS_ACCOUNT_NO`에 계좌번호 입력 (형식: `12345678-01`)

⚠️ **KIS는 TR_ID(거래 코드)가 종종 개편됩니다.** 주문/조회가 실패하면
가장 먼저 `config/config.yaml`의 `trading.kis.tr_id` 값을
[KIS Developers 포털](https://apiportal.koreainvestment.com)의
최신 문서와 대조해서 갱신하세요. 코드 수정 없이 config 값만 바꾸면 됩니다.

## 실행

```bash
# 1) 워크포워드 백테스트
python main.py --mode backtest

# 2) 모의투자 자동매매 루프 시작 (Ctrl+C로 중단)
python main.py --mode paper
```

## 설정 변경

`config/config.yaml` 하나로 대부분을 제어합니다:
- `market.tickers.kr`: 대상 종목 리스트 (6자리 종목코드)
- `data.start_date` / `interval`: 데이터 수집 기간/주기
- `features.technical_indicators`: 사용할 기술적 지표
- `model.classifier_type` / `regressor_type`: 모델 종류
- `backtest.signal_buy_threshold` / `signal_sell_threshold`: 매매 신호 임계값
- `trading.mode`: `paper`(모의투자) / `live`(실전, ⚠️ 신중히 사용)
- `trading.kis.tr_id`: KIS API 거래 코드 (개편 시 여기만 갱신)

## 알려진 단순화 (다음 개선 대상)

- `backtest_engine.py`: 당일 종가로 신호 생성 + 같은 날 종가 체결 (실전은
  t일 신호 → t+1일 시가 체결로 개선 필요)
- `KISBroker.is_market_open()`: 시간대만으로 판단 (공휴일/임시휴장 미반영,
  KIS 국내휴장일조회 API 연동 필요)
- `main.py`의 워크포워드: 여러 종목의 상장일이 다를 경우 정교한 정렬 로직 필요
- 회귀 모델의 예측값은 절대치보다 종목 간 상대 랭킹으로 활용하는 것을 권장
- KIS 잔고조회 응답 필드명(`dnca_tot_amt` 등)은 실제 API 응답으로 검증 필요
  (개발 환경 네트워크 제약으로 문서 기준 작성, 실사용 전 확인 권장)

## 디렉토리 구조

```
src/
├── data_collector/  # 시세 수집 (한국: FinanceDataReader / 미국: Alpaca)
├── features/        # 기술지표 + 타겟 라벨링
├── models/          # LightGBM 분류/회귀 + 워크포워드 분할기
├── backtest/         # Portfolio(회계) + BacktestEngine(시뮬레이션) + metrics
└── trading/           # BaseBroker + KISBroker(한국)/AlpacaBroker(미국) + TradingExecutor
```

