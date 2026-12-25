import json
from dataclasses import replace
from datetime import date
from typing import Any

import streamlit as st

from trading_system.application.backtest_service import BacktestService
from trading_system.data.types import DataError
from trading_system.domain.backtest import Allocation, BacktestPolicy, BacktestRequest, Strategy
from trading_system.ui.components import (
    ACCENT,
    DRAWDOWN_COLOR,
    KOSDAQ_COLOR,
    KOSPI_COLOR,
    TableRow,
    line_chart,
    show_table,
)

ERR = (DataError, OSError, ValueError)


def backtest_screen(service: BacktestService, defaults: BacktestPolicy) -> None:
    st.markdown(":blue-badge[이벤트 백테스트] :gray-badge[BACKTEST]")
    try:
        indices = service.indices()
        sessions = sorted(set().union(*(series.keys() for series in indices.values())))
    except ERR as error:
        st.error(str(error))
        return
    if len(sessions) < 2:
        st.info("백테스트에는 데이터 관리에서 저장한 지수 일봉이 필요합니다.")
        return
    days = st.date_input(
        "백테스트 기간",
        (sessions[max(0, len(sessions) - 65)], sessions[-1]),
        min_value=sessions[0],
        max_value=sessions[-1],
        key="backtest-dates",
    )
    first, last = (days[0], days[1]) if isinstance(days, tuple) and len(days) == 2 else (None, None)
    selected = st.selectbox("신호 전략", tuple(Strategy), index=1, key="backtest-strategy")
    strategy = selected or Strategy.MOMENTUM
    symbols: list[str] = []
    model_id = None
    if strategy is Strategy.MODEL:
        versions = service.model_versions()
        model_id = st.selectbox(
            "모델 버전",
            list(versions),
            key="backtest-model",
            format_func=lambda key: f"{key[:8]} · {str(versions[key]['created_at'])[:16]} UTC",
        )
        if model_id is None:
            st.info("예측 모니터에서 전체 유니버스가 검증된 종목 예측을 먼저 저장하세요.")
    else:
        available = service.symbols()
        symbols = st.multiselect(
            "원주가 일봉 종목",
            available,
            default=available[:10],
            key="backtest-symbols",
        )
        if not available:
            st.info("데이터 관리에서 종목 원주가 일봉과 기준정보를 먼저 수집하세요.")
        st.caption("선택 종목의 과거 일봉을 재생합니다. 월별 유니버스는 모델 전략에서 검증합니다.")

    with st.form("backtest-settings"):
        top = st.columns(4)
        capital = top[0].number_input(
            "초기 자본 (원)",
            min_value=1_000,
            value=10_000_000,
            step=100_000,
            key="backtest-capital",
        )
        holding = top[1].number_input(
            "최대 보유 거래일",
            min_value=1,
            value=defaults.holding_days,
            key="backtest-holding",
        )
        allocation = top[2].selectbox(
            "배분 방식", tuple(Allocation), index=tuple(Allocation).index(defaults.allocation)
        )
        positions = top[3].number_input(
            "최대 보유 종목 수",
            min_value=1,
            value=defaults.max_positions,
        )
        with st.expander("거래비용과 체결 가정", expanded=True):
            cols = st.columns(4)
            buy = cost_input(cols[0], "매수 수수료 (bp)", defaults.buy_fee_bps, "backtest-buy-fee")
            sell = cost_input(
                cols[1], "매도 수수료 (bp)", defaults.sell_fee_bps, "backtest-sell-fee"
            )
            tax = cost_input(cols[2], "기본 매도세 (bp)", defaults.tax_bps, "backtest-tax")
            slip = cost_input(cols[3], "편도 슬리피지 (bp)", defaults.slippage_bps, "backtest-slip")
            left, right = st.columns(2)
            participation = percent_input(
                left,
                "직전 거래량 참여 한도 (%)",
                defaults.participation_pct,
                "backtest-participation",
                minimum=0.01,
            )
            settlement = right.number_input(
                "매도 대금 재사용 대기 (거래일)",
                min_value=0,
                max_value=5,
                value=defaults.settlement_days,
                key="backtest-settlement",
            )
            st.caption(
                "매도세는 실험 입력값입니다. 날짜·시장별 세율 파일을 넣으면 우선 적용합니다."
            )
        with st.expander("리스크 한도"):
            left, center, right = st.columns(3)
            symbol_cap = percent_input(
                left,
                "종목별 최대 비중 (%)",
                defaults.max_symbol_pct,
                "backtest-symbol-cap",
                minimum=0.01,
            )
            exposure = percent_input(
                center,
                "최대 총노출 (%)",
                defaults.max_exposure_pct,
                "backtest-exposure",
                minimum=0.01,
            )
            cash = percent_input(
                right, "최소 현금 비중 (%)", defaults.cash_reserve_pct, "backtest-cash"
            )
            sector = percent_input(
                left, "산업군 최대 비중 (%)", defaults.max_sector_pct, "backtest-sector"
            )
            stop = percent_input(center, "종가 손절 (%)", defaults.stop_loss_pct, "backtest-stop")
            daily = percent_input(
                right, "일일 손실 한도 (%)", defaults.daily_loss_pct, "backtest-daily"
            )
            drawdown = percent_input(
                left, "최대 낙폭 한도 (%)", defaults.max_drawdown_pct, "backtest-drawdown"
            )
            edge = cost_input(
                center, "모델 최소 초과 기대수익 (bp)", defaults.min_edge_bps, "backtest-edge"
            )
            emergency = right.checkbox("신규 매수 중지", value=defaults.emergency_stop)
            st.caption("산업군·손절·일일 손실·낙폭의 0%는 해당 한도를 끕니다.")
        can_run = isinstance(first, date) and isinstance(last, date) and first < last
        clicked = st.form_submit_button(
            "백테스트 실행",
            key="backtest-run",
            type="primary",
            disabled=not (can_run and (model_id or symbols)),
        )

    if clicked and isinstance(first, date) and isinstance(last, date):
        try:
            settings = replace(
                defaults,
                buy_fee_bps=buy,
                sell_fee_bps=sell,
                tax_bps=tax,
                slippage_bps=slip,
                participation_pct=participation,
                settlement_days=settlement,
                holding_days=holding,
                max_positions=positions,
                allocation=allocation or Allocation.EQUAL,
                max_symbol_pct=symbol_cap,
                max_exposure_pct=exposure,
                cash_reserve_pct=cash,
                max_sector_pct=sector,
                stop_loss_pct=stop,
                daily_loss_pct=daily,
                max_drawdown_pct=drawdown,
                emergency_stop=emergency,
                min_edge_bps=edge,
            )
            with st.spinner("장 마감 신호와 다음 시가 체결을 재생하는 중입니다."):
                result = service.run(
                    BacktestRequest(first, last, capital, strategy, settings),
                    symbols,
                    model_id,
                    indices,
                )
        except ERR as error:
            st.session_state.pop("backtest-result", None)
            st.error(str(error))
        else:
            st.session_state["backtest-result"] = result
    if "backtest-result" in st.session_state:
        show_result(st.session_state["backtest-result"])


def cost_input(column: Any, label: str, value: float, key: str) -> float:
    return float(
        column.number_input(
            label,
            min_value=0.0,
            max_value=1000.0,
            value=float(value),
            step=1.0,
            key=key,
        )
    )


def percent_input(
    column: Any,
    label: str,
    value: float,
    key: str,
    *,
    minimum: float = 0.0,
) -> float:
    return float(
        column.number_input(
            label,
            min_value=minimum,
            max_value=100.0,
            value=float(value),
            step=0.5,
            key=key,
        )
    )


def show_result(result: dict[str, Any]) -> None:
    metrics = result["metrics"]
    request = result["request"]
    curve = result["equity"]
    capital = request["capital"]
    st.success(f"백테스트 저장 완료 · {result['id'][:8]}")
    st.caption(
        f"{request['strategy']} · {curve[0]['session']} ~ {curve[-1]['session']} · "
        f"초기 자본 ₩{capital:,}"
    )
    if result["missing_symbols"]:
        st.warning(f"원주가 누락 종목 · {', '.join(result['missing_symbols'])}")
    if any(point["stale_marks"] for point in curve):
        st.warning("일부 보유 종목의 평가에 마지막 유효 종가를 사용했습니다.")
    if result["holdings"]:
        st.caption("종료일 보유분은 종가로 평가했습니다. 미청산 수량은 아래에 표시됩니다.")
    costs = sum(metrics[key] for key in ("fees", "tax", "slippage"))
    one, two, three, four = st.columns(4)
    one.metric("순수익률", f"{metrics['total_return']:+.2%}")
    two.metric("최대 낙폭", f"{metrics['max_drawdown']:.2%}")
    three.metric("총 거래비용", f"₩{costs:,.0f}")
    four.metric("체결 횟수", str(metrics["fills"]))
    st.caption(
        f"수수료 ₩{metrics['fees']:,.0f} · 매도세 ₩{metrics['tax']:,.0f} · "
        f"슬리피지와 호가 반올림 ₩{metrics['slippage']:,.0f}"
    )

    equity_rows: list[TableRow] = [
        {"날짜": point["session"], "구분": "포트폴리오", "값": float(point["equity"]) / capital - 1}
        for point in curve
    ]
    equity_rows.extend(
        {"날짜": day, "구분": market, "값": value}
        for market, points in result["benchmarks"].items()
        for day, value in points.items()
    )
    line_chart(
        equity_rows,
        title="누적 수익률",
        colors={"포트폴리오": ACCENT, "KOSPI": KOSPI_COLOR, "KOSDAQ": KOSDAQ_COLOR},
        filled=False,
    )
    line_chart(
        [{"날짜": point["session"], "구분": "낙폭", "값": point["drawdown"]} for point in curve],
        title="최대점 대비 낙폭",
        colors={"낙폭": DRAWDOWN_COLOR},
    )

    with st.expander("성과 지표"):
        fields = (
            ("cagr", "CAGR", ".2%"),
            ("sharpe", "Sharpe", ".3f"),
            ("sortino", "Sortino", ".3f"),
            ("calmar", "Calmar", ".3f"),
            ("win_rate", "매도 체결 승률", ".2%"),
            ("profit_factor", "Profit Factor", ".3f"),
            ("mean_pnl", "매도 체결 평균 손익 (원)", ",.0f"),
            ("mean_holding", "평균 보유 거래일", ".2f"),
            ("turnover", "거래회전율", ".2%"),
            ("excess_KOSPI", "KOSPI 초과수익률", ".2%"),
            ("excess_KOSDAQ", "KOSDAQ 초과수익률", ".2%"),
        )
        show_table(
            [
                {
                    "지표": label,
                    "값": format(metrics[key], fmt) if metrics.get(key) is not None else "—",
                }
                for key, label, fmt in fields
            ]
        )
    st.subheader("주문·체결 내역")
    show_table(
        [
            {
                "신호일": row["order"]["request"]["signal_session"],
                "주문일": row["session"],
                "종목": row["order"]["request"]["symbol"],
                "구분": row["order"]["request"]["side"],
                "상태": row["status"],
                "요청": row["order"]["request"]["quantity"],
                "체결": row["filled"],
                "시가": row["open_price"] or "—",
                "체결가": row["price"] or "—",
                "수수료": row["fee"],
                "매도세": row["tax"],
                "슬리피지": row["slippage"],
                "사유": row["reason"],
            }
            for row in result["orders"]
        ],
        empty="조건에 해당하는 주문이 없습니다.",
    )
    with st.expander("리스크 이력과 종료일 보유"):
        show_table(
            [
                {
                    "날짜": event["session"],
                    "종목": event["symbol"] or "계좌",
                    "사유": event["reason"],
                }
                for event in result["risks"]
            ],
            empty="기록된 리스크 이벤트가 없습니다.",
        )
        show_table(
            [
                {
                    "종목": code,
                    "수량": holding["shares"],
                    "시장": holding["market"],
                    "평가에 사용한 종가": holding["last_price"],
                }
                for code, holding in result["holdings"].items()
            ],
            empty="종료일 보유 종목이 없습니다.",
        )
    st.download_button(
        "백테스트 보고서 JSON",
        data=json.dumps(result, ensure_ascii=False, indent=2),
        file_name=f"backtest-{result['id']}.json",
        mime="application/json",
    )
