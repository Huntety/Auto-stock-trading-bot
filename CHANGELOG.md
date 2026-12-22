# 변경 기록

## 0.3.0 · Phase 2

- 토스증권 OAuth2와 국내 종목 목록·기본 정보, 원주가·수정주가 일봉 및 투자자별 수급 조회
- 토스 원본 JSON 및 정제 Parquet 저장, DuckDB 조회와 SQLite 수집 이력
- EXE 데이터 관리에서 수집 시작·중지, 구간 재조회, 진행 및 오류 표시

## 0.2.0 · Phase 1

- 다크 테마의 대시보드 10개 화면과 Mock 데이터 연결
- 수집·학습·백테스트 진행 예시, 시장 필터 및 YAML 미리보기 추가
- Windows x64 WebView2 실행 파일, 브라우저 렌더링 점검과 CI 아티팩트 추가

## 0.1.0 · Phase 0

- Python 3.12 개발 환경, YAML 설정 및 실행 진입점 추가
- 가격·예측·주문 도메인 모델과 기능별 Protocol 정의
- 백테스트·모의 모드별 SQLite 상태 초기화 및 설정 검사
- pytest, Ruff, mypy 및 Windows·Ubuntu GitHub Actions 검사 구성
