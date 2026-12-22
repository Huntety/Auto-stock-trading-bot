from statistics import correlation

import streamlit as st

from trading_system.application.demo_dashboard import (
    DEMO_DATE,
    STARTING_VALUE,
    DemoDashboard,
    SampleStock,
)
from trading_system.application.demo_jobs import (
    BacktestInputs,
    DemoJobs,
    JobKind,
    JobStatus,
    TrainingInputs,
)
from trading_system.domain.market import Market
from trading_system.domain.trading import RunMode
from trading_system.infrastructure.settings import ConfigurationError
from trading_system.ui.components import (
    ACCENT,
    DRAWDOWN_COLOR,
    TableRow,
    equity_chart,
    job_panel,
    line_chart,
    show_table,
)
from trading_system.ui.market_data import live_data


def market_filter(key: str) -> Market | None:
    selected = st.selectbox("시장", ("전체", Market.KOSPI.value, Market.KOSDAQ.value), key=key)
    return None if selected == "전체" else Market(selected)


def account_metrics(service: DemoDashboard) -> None:
    holdings = service.holdings()
    full_curve = service.curve()
    equity = full_curve[-1].equity
    previous = full_curve[-2].equity
    cash = equity - sum(holding.market_value for holding in holdings)
    one, two, three, four = st.columns(4, gap="small")
    one.metric("총자산", f"₩{equity:,.0f}", f"{(equity / previous - 1):+.2%} 일간")
    two.metric("가용 현금", f"₩{cash:,.0f}", f"{cash / equity:.1%} 비중", delta_color="off")
    three.metric("누적 수익률", f"{equity / STARTING_VALUE - 1:+.2%}")
    four.metric("보유 종목", f"{len(holdings)}개")


def show_holdings(service: DemoDashboard) -> None:
    rows: list[TableRow] = [
        {
            "종목": holding.stock.name,
            "수량": holding.quantity,
            "평가금액": f"₩{holding.market_value:,}",
            "수익률": f"{holding.profit_rate:+.2%}",
        }
        for holding in service.holdings()
    ]
    show_table(rows)


def show_orders(service: DemoDashboard, status: str = "전체", limit: int | None = None) -> None:
    rows: list[TableRow] = [
        {
            "거래일": order.session.isoformat(),
            "종목": order.name,
            "구분": order.side,
            "수량": order.quantity,
            "가격": f"₩{order.price:,}",
            "상태": order.status,
        }
        for order in service.orders()
        if status == "전체" or order.status == status
    ]
    show_table(rows[:limit])


def overview(service: DemoDashboard, _jobs: DemoJobs) -> None:
    account_metrics(service)
    main, side = st.columns([2.5, 1], gap="medium")
    with main, st.container(border=True):
        heading, filter_column = st.columns([2.5, 1.3])
        heading.subheader("포트폴리오 추이")
        window = filter_column.segmented_control(
            "표시 기간",
            ("1개월", "3개월"),
            default="3개월",
            key="dashboard-window",
            label_visibility="collapsed",
        )
        full = service.curve()
        equity_chart(full[-20:] if window == "1개월" else full)
    with side, st.container(border=True):
        st.subheader("시장 국면")
        full = service.curve()
        kospi_change = full[-1].kospi / full[-2].kospi - 1
        kosdaq_change = full[-1].kosdaq / full[-2].kosdaq - 1
        st.markdown(f"**KOSPI**　:green-badge[상승]　{kospi_change:+.2%}")
        st.markdown(f"**KOSDAQ**　:gray-badge[횡보]　{kosdaq_change:+.2%}")
        st.divider()
        st.progress(0.37, text="시장 위험도 · 37 / 100")
        st.caption("예시 시장 국면과 위험도")

    positions, activity = st.columns([1, 1.45], gap="medium")
    with positions, st.container(border=True):
        st.subheader("보유 종목")
        show_holdings(service)
    with activity, st.container(border=True):
        st.subheader("최근 주문")
        show_orders(service, limit=3)


def data_manager(service: DemoDashboard, jobs: DemoJobs) -> None:
    source = st.radio("데이터 출처", ("토스증권", "Mock"), key="data-source", horizontal=True)
    if source == "토스증권":
        try:
            settings = service.settings()
        except (ConfigurationError, OSError) as error:
            st.error(f"설정을 불러오지 못했습니다. {error}")
            return
        live_data(service.config_path, settings.data_root)
        return

    st.markdown(":blue-badge[MOCK]")
    market = market_filter("data-market")
    stocks = service.universe(market)
    one, two, three = st.columns(3)
    one.metric("예시 종목", f"{len(stocks)}개")
    two.metric("관측 종료일", DEMO_DATE.isoformat())
    three.metric("외부 수집", "연결 대기")
    with st.container(border=True):
        st.subheader("수집 진행 예시")
        job_panel(jobs, JobKind.COLLECTION)
    st.subheader("가격·수급 예시")
    show_table(
        [
            {
                "코드": stock.symbol,
                "시장": stock.market,
                "종목": stock.name,
                "종가": f"₩{stock.close:,}",
                "외국인 순매수 예시": f"₩{stock.flow:+,}",
                "출처": "Mock",
            }
            for stock in stocks
        ]
    )
    st.caption("결측 및 오류 집계는 실제 데이터 공급자 연동 단계에서 생성됩니다.")


def universe_monitor(service: DemoDashboard, _jobs: DemoJobs) -> None:
    filter_column, eligibility = st.columns([1, 2])
    with filter_column:
        market = market_filter("universe-market")
    with eligibility:
        include_excluded = st.toggle("제외 종목 포함", value=True, key="include-excluded")
    members = service.universe(market)
    stocks = [item for item in members if include_excluded or item.membership != "제외"]
    kospi, kosdaq, changes = st.columns(3)
    kospi.metric(
        "KOSPI 편입", sum(s.market is Market.KOSPI and s.membership != "제외" for s in members)
    )
    kosdaq.metric(
        "KOSDAQ 편입", sum(s.market is Market.KOSDAQ and s.membership != "제외" for s in members)
    )
    changes.metric("신규 편입", sum(s.membership == "신규 편입" for s in members))
    show_table(
        [
            {
                "코드": stock.symbol,
                "종목": stock.name,
                "시장": stock.market,
                "업종": stock.industry,
                "20일 거래대금 중앙값": f"₩{stock.median_turnover:,}",
                "구성": stock.membership,
                "제외 사유": stock.reason if stock.membership == "제외" else "",
            }
            for stock in sorted(stocks, key=lambda item: item.median_turnover, reverse=True)
        ]
    )


def stock_label(stock: SampleStock) -> str:
    return f"{stock.name} · {stock.symbol}"


def feature_analysis(service: DemoDashboard, _jobs: DemoJobs) -> None:
    first, second = st.columns(2)
    stock = first.selectbox(
        "종목", service.universe(), format_func=stock_label, key="feature-stock"
    )
    feature = second.selectbox("특징", ("모멘텀", "상대 거래량", "변동성"), key="feature-group")
    points = service.features(stock)
    series = {
        "모멘텀": [point.momentum for point in points],
        "상대 거래량": [point.relative_volume for point in points],
        "변동성": [point.volatility for point in points],
    }
    current = series[feature]
    axis_format = ".2f" if feature == "상대 거래량" else ".1%"
    with st.container(border=True):
        st.subheader(f"{feature} 추이")
        line_chart(
            [
                {"날짜": point.session.isoformat(), "구분": feature, "값": value}
                for point, value in zip(points, current, strict=True)
            ],
            title=feature,
            colors={feature: ACCENT},
            axis_format=axis_format,
        )
    left, right = st.columns(2)
    with left:
        st.subheader("분포")
        limits = st.columns(2)
        limits[0].metric("최솟값", format(min(current), axis_format))
        limits[1].metric("최댓값", format(max(current), axis_format))
    with right:
        st.subheader("특징 상관계수")
        show_table(
            [
                {"특징": name, "선택 특징과 상관계수": round(correlation(current, values), 3)}
                for name, values in series.items()
            ]
        )
    with st.expander("예시 모델의 특징 중요도"):
        show_table(
            [
                {"특징": name, "중요도 예시": weight}
                for name, weight in zip(series, (0.52, 0.31, 0.17), strict=True)
            ]
        )


def model_training(_service: DemoDashboard, jobs: DemoJobs) -> None:
    left, right = st.columns(2)
    model = left.selectbox(
        "모델",
        ("모멘텀 기준 모델", "LightGBM Regressor", "LightGBM LambdaRank"),
        key="training-model",
    )
    window = right.selectbox(
        "학습 기간 예시", ("최근 3년", "최근 5년", "최근 10년"), key="training-window"
    )
    with st.container(border=True):
        st.subheader("학습 진행 예시")
        job = job_panel(jobs, JobKind.TRAINING, TrainingInputs(model, window))
    if job.status is JobStatus.COMPLETED and isinstance(job.inputs, TrainingInputs):
        st.success(f"{job.inputs.model} · {job.inputs.window} · 예시 결과 표시")
        show_table(
            [
                {"모델": "모멘텀 기준 모델", "Rank IC 예시": 0.031, "MAE 예시": "—"},
                {"모델": "LightGBM Regressor", "Rank IC 예시": 0.049, "MAE 예시": 0.024},
                {"모델": "LightGBM LambdaRank", "Rank IC 예시": 0.066, "MAE 예시": "—"},
            ]
        )
    st.caption("진행률과 결과는 학습 화면을 검증하기 위한 Mock 데이터입니다.")


def prediction_monitor(service: DemoDashboard, _jobs: DemoJobs) -> None:
    market = market_filter("prediction-market")
    st.markdown(":green-badge[KOSPI 상승] :gray-badge[KOSDAQ 횡보]")
    st.caption(f"{DEMO_DATE:%Y.%m.%d} 장 마감 기준 예시 · 순위 점수와 예상 수익률은 별도 값")
    all_predictions = service.predictions()
    rows: list[TableRow] = []
    for rank, stock in enumerate(all_predictions, start=1):
        if market is not None and stock.market != market:
            continue
        three, five, ten = stock.expected_return
        rows.append(
            {
                "순위": rank,
                "종목": stock.name,
                "시장": stock.market,
                "순위 점수": stock.rank_score,
                "3일": f"{three:+.2%}",
                "5일": f"{five:+.2%}",
                "10일": f"{ten:+.2%}",
                "신호 예시": stock.signal,
                "사유": stock.reason,
            }
        )
    show_table(rows)


def backtest(service: DemoDashboard, jobs: DemoJobs) -> None:
    a, b, c, d = st.columns(4)
    strategy = a.selectbox("전략", ("모멘텀", "동일 비중"), key="backtest-strategy")
    sessions = b.selectbox("구간 (예시 관측일)", (20, 40, 65), index=2, key="backtest-period")
    capital = c.number_input(
        "초기 자본 (원)",
        min_value=1_000_000,
        max_value=1_000_000_000,
        value=STARTING_VALUE,
        step=1_000_000,
        key="backtest-capital",
    )
    fee = d.number_input(
        "거래비용 (bp)",
        min_value=0,
        max_value=200,
        value=15,
        step=1,
        key="backtest-fee",
    )
    with st.container(border=True):
        job = job_panel(jobs, JobKind.BACKTEST, BacktestInputs(strategy, sessions, capital, fee))
    if job.status is not JobStatus.COMPLETED or not isinstance(job.inputs, BacktestInputs):
        st.caption("예시 실행을 시작하면 선택한 조건의 성과 화면을 확인할 수 있습니다.")
        return

    result = service.backtest(job.inputs)
    st.caption(
        f"{job.inputs.strategy} · {result.points[0].session:%Y.%m.%d}–"
        f"{result.points[-1].session:%Y.%m.%d} · 예시 자본 ₩{job.inputs.initial_cash:,}"
    )
    metrics = st.columns(4)
    metrics[0].metric("누적 수익률", f"{result.total_return:+.2%}")
    metrics[1].metric("최대 낙폭", f"{result.max_drawdown:.2%}")
    metrics[2].metric("거래비용", f"₩{result.costs:,}")
    metrics[3].metric("체결 횟수", result.trades)
    with st.container(border=True):
        st.subheader("포트폴리오 · 벤치마크")
        equity_chart(result.points)
    with st.container(border=True):
        st.subheader("낙폭 추이")
        line_chart(
            [
                {"날짜": point.session.isoformat(), "구분": "낙폭", "값": point.drawdown}
                for point in result.points
            ],
            title="낙폭",
            colors={"낙폭": DRAWDOWN_COLOR},
            height=145,
            filled=True,
        )
    st.subheader("월별 수익률")
    show_table(
        [
            {
                "월": month,
                "수익률": f"{value:+.2%}",
                "기간 최대 낙폭": f"{result.drawdown_by_month[month]:.2%}",
            }
            for month, value in result.monthly_returns.items()
        ]
    )
    with st.expander("주문 내역 양식 예시"):
        show_orders(service)


def paper_trading(service: DemoDashboard, _jobs: DemoJobs) -> None:
    account_metrics(service)
    st.info("가상 계좌 예시 · 주문 기능은 모의투자 엔진 연결 단계에서 제공됩니다.")
    with st.container(border=True):
        st.subheader("보유 종목")
        show_holdings(service)
    with st.container(border=True):
        st.subheader("모의 주문 내역")
        status = st.segmented_control(
            "주문 상태",
            ("전체", "체결", "미체결"),
            key="paper-status",
            default="전체",
        )
        show_orders(service, status or "전체")


def live_trading(_service: DemoDashboard, _jobs: DemoJobs) -> None:
    st.warning("실전 거래 비활성화 · 토스증권 계좌 연결 대기")
    cells = st.columns(3)
    cells[0].metric("토스증권 연결", "연결 안 됨")
    cells[1].metric("자동매매", "꺼짐")
    cells[2].metric("주문", "비활성")
    with st.container(border=True):
        st.subheader("실전 주문과 위험 관리")
        st.caption("실계좌 확인과 주문 제어는 실전 연동 및 별도 활성화 승인 후 사용할 수 있습니다.")
        st.button("자동매매 활성화", disabled=True, key="live-enable")
        st.button("비상 신규 주문 중지", disabled=True, key="live-stop")


def system_settings(service: DemoDashboard, _jobs: DemoJobs) -> None:
    try:
        settings = service.settings()
    except (ConfigurationError, OSError) as error:
        st.error(f"설정을 불러오지 못했습니다. {error}")
        return
    mode = settings.mode
    strategy = settings.strategy
    cells = st.columns(3)
    cells[0].metric("현재 CLI 모드", mode.value)
    cells[1].metric("예측 기간", " / ".join(map(str, strategy.horizons)))
    cells[2].metric("보유 기간", f"{strategy.min_holding_days}–{strategy.max_holding_days}일")
    st.caption(f"config.yaml · 상태 경로 {settings.state_path}")
    with st.form("preview-settings"):
        st.subheader("YAML 변경 미리보기")
        st.caption(
            "생성된 YAML을 복사할 수 있습니다. 미리보기는 사이트의 설정을 저장하지 않습니다."
        )
        a, b, c = st.columns(3)
        selected = a.selectbox("모드 미리보기", tuple(RunMode), index=tuple(RunMode).index(mode))
        minimum = b.number_input(
            "최소 보유일", min_value=1, value=strategy.min_holding_days, step=1
        )
        maximum = c.number_input(
            "최대 보유일", min_value=1, value=strategy.max_holding_days, step=1
        )
        if st.form_submit_button("YAML 생성", type="primary"):
            try:
                preview = service.preview_settings(settings, selected, minimum, maximum)
            except ValueError as error:
                st.session_state.pop("yaml_preview", None)
                st.error(str(error))
            else:
                st.session_state["yaml_preview"] = preview
    if "yaml_preview" in st.session_state:
        st.code(st.session_state["yaml_preview"], language="yaml")
