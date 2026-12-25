# Phase 5 · 모델 학습과 예측

Windows에서 프로젝트의 `dist/AutoStock.exe`를 열고 **모델 학습**과 **예측 모니터**를 선택합니다.
배포 파일은 GitHub Actions의 `AutoStock-Windows-x64` 아티팩트에서도 받을 수 있습니다.

## EXE에서 실행

1. **데이터 관리**에서 종목 일봉과 KOSPI·KOSDAQ 지수를 모으고, **종목 유니버스**에서 해당
   기간의 검증된 월별 편입 결과를 준비합니다.
2. **특징 분석**에서 검증된 월별 유니버스를 대상으로 시점 검증 모드로 계산해 저장합니다.
   `data/research/training/<자료 ID>/`에 특징과 라벨이 있는 자료 묶음이 표시됩니다.
3. **모델 학습 → 종목 순위·수익률**에서 자료를 고르고 **모델 학습 시작**을 누릅니다. 시장
   국면 모델은 **시장 국면 Logistic Regression**에서 지수와 기간을 고릅니다.
4. 저장된 모델의 버전을 선택해 검증 지표, 특징 목록, 학습 및 검증 기간을 확인합니다.
5. **예측 모니터**에서 모델 버전과 기준 거래일을 선택하고 **예측 실행 및 저장**을 누릅니다.
   종목 예측에는 학습 당시와 가격 기준·KST 신호 시각이 같고 필요한 특징 열이 있는 자료가
   필요합니다. 기준 거래일은 검증 라벨 확정일 이후여야 합니다. 이전 버전은 같은 목록에서
   다시 선택할 수 있습니다.

## 모델과 검증

| 모델 | 입력과 결과 | 검증 지표 |
| --- | --- | --- |
| 규칙 기반 시장 국면 | KOSPI·KOSDAQ 각각의 최근 21개 지수 일봉에서 20거래일 변화율로 상승·횡보·하락을 판단하고, 일간 수익률로 연율화 변동성을 계산 | 지수 기준일과 위험도 표시 |
| Logistic Regression | 각 지수에서 KST 18:00까지 수집된 일봉으로 1·5·20거래일 변화율과 연율화 변동성을 계산. 다음 거래일 시가부터 설정한 보유 기간 뒤 시가까지의 수익률로 학습. 상승·횡보·하락 확률과 변동성 표시 | 정확도, 다수 클래스 정확도, Log loss |
| LightGBM LambdaRank | 같은 신호 거래일을 한 그룹으로 묶고 시장 대비 초과수익률 등급으로 학습. 기본 5거래일 순위 점수 출력 | NDCG@5, 모든 검증일에서 5거래일 모멘텀이 관측된 경우 동일 날짜의 모멘텀 NDCG@5 |
| LightGBM Regressor | 3·5·10거래일의 시가 기준 절대수익률을 기간별로 학습. 예측 수익률은 거래비용 차감 전 값 | MAE, RMSE, 학습 중앙값 기준 MAE |

검증은 모델별로 가장 최근 신호 거래일을 통째로 분리합니다. 첫 검증 거래일에 진입해
정답이 아직 확정되지 않은 행과 청산일이 검증 구간에 닿는 행은 학습에서 제외합니다.
특징 목록과 표준화 계수는 학습 구간에서만 결정합니다. LambdaRank는 정답과 특징이 모두
있는 완전한 종목 그룹만 학습·평가에 사용합니다. 유니버스 순위와 상위 비율은 해당 월의
검증 편입 종목 전체의 점수가 있을 때 표시됩니다. 미리보기 자료로 예측한 실행에는
미리보기 상태가 기록됩니다. 화면은 실험 모델과 예측 버전을 저장해 조회합니다.

설정은 `configs/config.yaml`의 `models` 항목에서 바꿀 수 있습니다. 기본값은 학습 20거래일
이상, 검증 5거래일 이상, 검증 비율 20%, 시드 42, 시장 국면 보유 기간 5거래일, 상승·하락
판정 기준 ±1%, 높은 변동성 기준 연율 25%입니다. LightGBM 반복 수, 학습률과 리프 수,
최소 리프 표본 수 및 로지스틱 정규화 계수도 이곳에서 조정합니다. 이전 YAML에는 기본값이
적용됩니다.

## 로컬 저장 형식

- `data/models/experiments/<버전 ID>/`에 모델과 `manifest.json`을 저장합니다. 원본 자료 ID,
  데이터 기간과 기준 시각, 학습·검증 일자, 제외 행 수, 특징 순서, 설정, 라이브러리 버전과
  지표가 포함됩니다. LightGBM은 원래 텍스트 형식을 쓰고, 시장 국면 모델은 계수·절편·
  표준화 정보를 JSON에 저장합니다.
- `data/models/predictions/<실행 ID>/manifest.json`에 모델 버전, 기준 거래일, 출처,
  결과를 기록합니다. 버전과 예측은 작성이 완료된 디렉터리 단위로 공개됩니다.

## 확인 방법

```powershell
uv sync --locked --group desktop
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy
uv run --locked pytest
uv run --locked python main.py check
uv run --locked --group desktop python -m PyInstaller --noconfirm AutoStock.spec
```

테스트는 격리된 합성 특징·라벨로 순위와 세 회귀 모델의 학습, 저장 버전 재선택, 예측 저장,
홀드아웃과 라벨 확정 시각 검증, 미리보기 학습 차단을 검증합니다. 합성 지수 일봉으로
로지스틱 확률과 규칙 기반 결과를 확인하고, Streamlit에서 학습부터 예측 이력까지 테스트합니다.
현재 개발 PC의 기존 시장 데이터는 지수의 규칙 기반 화면에 사용할 수 있습니다. 과거 일괄
수집으로 저장된 삼성전자 자료는 미리보기이며, 감독 학습에는 과거 신호 시각 기준으로
검증된 자료가 필요합니다.

[LightGBM LambdaRank 문서](https://lightgbm.readthedocs.io/en/stable/pythonapi/lightgbm.LGBMRanker.html) ·
[LightGBM 모델 저장 문서](https://lightgbm.readthedocs.io/en/stable/pythonapi/lightgbm.Booster.html) ·
[scikit-learn Logistic Regression 문서](https://scikit-learn.org/stable/modules/generated/sklearn.linear_model.LogisticRegression.html)
