import json
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import altair as alt
import lightgbm as lgb
import streamlit as st

from trading_system.application.validation_service import ValidationService
from trading_system.data.model_store import ResearchBundle, research_bundles
from trading_system.data.types import KST, DataError
from trading_system.domain.market import Market
from trading_system.domain.validation import (
    AdvancedPolicy,
    ValidationMethod,
    ValidationPolicy,
    ValidationTask,
)
from trading_system.ui.components import ACCENT, show_table

ERRORS = (DataError, OSError, ValueError, lgb.basic.LightGBMError)


def bundle_name(bundle: ResearchBundle) -> str:
    return bundle.label


def validation_screen(service: ValidationService, horizons: tuple[int, ...]) -> None:
    st.markdown(":blue-badge[연구 검증]")
    chosen_task = st.radio("비교 대상", tuple(ValidationTask), horizontal=True, key="study-task")
    method = st.selectbox("검증 방식", tuple(ValidationMethod), key="study-method")
    bundle = None
    interval: tuple[date, ...] = ()
    benchmark_cutoff = time(21)
    features: list[str] = []
    if chosen_task is ValidationTask.STOCKS:
        sources = research_bundles(service.root, training_only=True)
        bundle = st.selectbox(
            "검증된 특징·라벨 자료", sources, format_func=bundle_name, disabled=not sources
        )
        if bundle is None:
            st.info("특징 분석에서 시점 검증을 마친 월별 유니버스 학습 자료를 저장하세요.")
        else:
            try:
                features = bundle.feature_names()
            except ERRORS as error:
                st.error(str(error))
    else:
        today = datetime.now(KST).date()
        selected = st.date_input(
            "지수 신호 기간",
            (today - timedelta(days=365), today),
            max_value=today,
            key="study-market-range",
        )
        interval = selected if isinstance(selected, tuple) else ()
        benchmark_cutoff = st.time_input("지수 신호 시각 (KST)", time(21), key="study-regime-clock")
        benchmark_cutoff = benchmark_cutoff or time(21)
    if method is ValidationMethod.PURGED_CV:
        st.caption("검증 전후 자료를 사용하는 연구 교차검증입니다. 폴드 뒤 엠바고를 적용합니다.")
    elif method is ValidationMethod.HOLDOUT:
        st.caption(
            "마지막 거래일 구간을 평가합니다. 앞선 검증에서 선택한 설정을 고정한 뒤 실행하세요."
        )
    else:
        st.caption("당시 확정된 과거 라벨만으로 폴드마다 새로 학습하고 이후 거래일을 예측합니다.")

    advanced = (
        st.checkbox(
            "고급 모델·PPO 비교" if chosen_task is ValidationTask.STOCKS else "Gaussian HMM 비교",
            key="study-advanced",
            disabled=method is ValidationMethod.PURGED_CV,
        )
        and method is not ValidationMethod.PURGED_CV
    )
    if advanced and chosen_task is ValidationTask.STOCKS:
        st.caption("LSTM·Transformer는 수익률을 학습하고, PPO는 단일 보유 구간 정책을 비교합니다.")

    with st.form("validation-settings"):
        a, b, c = st.columns(3)
        minimum = a.number_input(
            "최소 학습 거래일", 3, 3_000, service.models.min_train_days, key="study-min-train"
        )
        held = b.number_input("최종 홀드아웃 거래일", 1, 500, 10, key="study-holdout")
        seed = c.number_input("학습 시드", 1, 2**31 - 1, service.models.seed, key="study-seed")
        block = 10
        folds = 4
        embargo = 5
        if method is ValidationMethod.WALK_FORWARD:
            block = a.number_input("폴드당 검증 거래일", 1, 500, 10, key="study-block")
        elif method is ValidationMethod.PURGED_CV:
            folds = a.number_input("CV 폴드 수", 2, 10, 4, key="study-folds")
            embargo = b.number_input("엠바고 거래일", 0, 500, 5, key="study-embargo")
        horizon = None
        top_k = 5
        omitted: list[str] = []
        window, epochs = 8, 10
        replay = False
        if chosen_task is ValidationTask.STOCKS:
            horizon = a.selectbox(
                "순위·수익률 비교 기간",
                horizons,
                index=horizons.index(5) if 5 in horizons else 0,
                key="study-horizon",
            )
            top_k = b.number_input("상위 종목 수 K", 1, 100, 5, key="study-top")
            replay = c.checkbox(
                "비용·리스크 민감도 재생",
                disabled=method is ValidationMethod.PURGED_CV,
                key="study-replay",
            )
            omitted = st.multiselect("비교에서 제외할 특징", features, key="study-ablation")
            if advanced:
                window = b.number_input("시계열 길이", 3, 30, window, key="advanced-window")
                epochs = c.number_input("고급 모델 학습 반복", 1, 40, epochs, key="advanced-epochs")
        ready = (
            bundle is not None and horizon is not None and bool(features)
            if chosen_task is ValidationTask.STOCKS
            else len(interval) == 2
        )
        execute = st.form_submit_button(
            "검증 실행", key="validation-run", type="primary", disabled=not ready
        )

    if execute and method is not None:
        try:
            settings = ValidationPolicy(method, minimum, block, folds, embargo, held)
            runner = ValidationService(
                service.root, replace(service.models, seed=seed), service.backtest
            )
            with st.spinner("폴드마다 학습하고 같은 거래일의 벤치마크와 비교하는 중입니다."):
                if bundle is not None and horizon is not None:
                    report = runner.stock_study(
                        bundle,
                        settings,
                        horizon,
                        top_k,
                        ablated=frozenset(omitted),
                        replay=replay,
                        advanced=AdvancedPolicy(window=window, epochs=epochs) if advanced else None,
                    )
                elif len(interval) == 2:
                    market = Market.KOSPI if chosen_task is ValidationTask.KOSPI else Market.KOSDAQ
                    report = runner.regime_study(
                        market,
                        settings,
                        interval[0],
                        interval[1],
                        as_of=datetime.now(UTC),
                        advanced=advanced,
                        signal_time=benchmark_cutoff,
                    )
                else:
                    raise DataError("검증 자료를 선택하세요.")
        except ERRORS as error:
            st.error(str(error))
        else:
            st.session_state["study-report"] = report["id"]
            st.success(f"검증 보고서 저장 완료 · {report['id'][:8]}")

    reports = service.recent()
    if not reports:
        return
    st.subheader("저장된 검증 비교")
    selected_id = st.selectbox(
        "검증 보고서",
        list(reports),
        key="study-report",
        format_func=lambda key: f"{reports[key]['settings']['method']} · {key[:8]} · "
        f"{str(reports[key]['created_at'])[:16]} UTC",
    )
    if selected_id is not None:
        render_report(reports[selected_id])


def _display(metric: str, value: float) -> str:
    return (
        f"{value:+.2%}"
        if metric.endswith("수익률")
        else f"{value:.2%}"
        if metric in {"정확도", "MAE", "RMSE"} or metric.startswith("Precision@")
        else f"{value:.4f}"
    )


def render_report(report: dict[str, Any]) -> None:
    method = report["settings"]["method"]
    source = report["source"]
    label = source.get("market", "종목 순위·수익률")
    test_days = sum(len(fold["test"]) for fold in report["folds"])
    st.caption(
        f"{method} · {label} · {report['horizon']}거래일 · 평가 {test_days}일 · "
        f"자료 {source['start']} ~ {source['end']}"
    )
    if report.get("advanced"):
        total = sum(fold.get("fit_seconds", 0) for fold in report["folds"])
        st.caption(f"고급 실험 · 폴드 학습 및 평가 {total:.2f}초")
    for note in report["notes"]:
        st.info(note)
    if method == ValidationMethod.PURGED_CV:
        st.caption("검증 뒤의 거래일을 학습에 쓴 폴드 수와 일수를 아래 표에서 확인할 수 있습니다.")
    options = list(dict.fromkeys(row["metric"] for row in report["summary"]))
    selected_metric = st.selectbox("비교 지표", options, key="study-metric")
    if selected_metric:
        markers = [row for row in report["summary"] if row["metric"] == selected_metric]
        chart = (
            alt.Chart({"values": markers})
            .mark_bar(color=ACCENT, cornerRadiusEnd=4)
            .encode(
                y=alt.Y("model:N", title=None, sort="-x"),
                x=alt.X("value:Q", title=selected_metric),
                tooltip=[
                    alt.Tooltip("model:N", title="모델"),
                    alt.Tooltip("value:Q", title=selected_metric, format=".5f"),
                    alt.Tooltip("days:Q", title="평가일"),
                ],
            )
            .properties(height=max(130, 28 * len(markers)))
        )
        st.altair_chart(chart, width="stretch")
    st.subheader("모델·벤치마크 성능")
    show_table(
        [
            {
                "모델·기준": row["model"],
                "지표": row["metric"],
                "값": _display(row["metric"], row["value"]),
                "평가 거래일": row["days"],
                "관측 수": row["observations"],
            }
            for row in report["summary"]
        ]
    )
    st.subheader("폴드와 라벨 제외")
    show_table(
        [
            {
                "폴드": number,
                "학습 범위": f"{fold['train'][0]} ~ {fold['train'][-1]}",
                "검증 범위": f"{fold['test'][0]} ~ {fold['test'][-1]}",
                "라벨 종료": fold["test_through"],
                "학습 일수": len(fold["train"]),
                "검증 일수": len(fold["test"]),
                "중첩 제거": len(fold["purged"]),
                "엠바고 제거": len(fold["embargoed"]),
                "검증 뒤 학습": fold["future_training_days"],
            }
            for number, fold in enumerate(report["folds"], start=1)
        ]
    )
    with st.expander("폴드별 지표와 세부 날짜"):
        for number, fold in enumerate(report["folds"], start=1):
            st.markdown(f"**폴드 {number}**")
            show_table(
                [
                    {
                        "모델·기준": row["model"],
                        "지표": row["metric"],
                        "값": _display(row["metric"], row["value"]),
                    }
                    for row in fold["scores"]
                ]
            )
        st.json(
            {
                "최종 홀드아웃": report["reserved_holdout"],
                "홀드아웃 경계 제외": report["holdout_boundary_excluded"],
                "날짜·특징 기록": [
                    {k: v for k, v in fold.items() if k != "scores"} for fold in report["folds"]
                ],
            },
            expanded=False,
        )
    if report["sensitivity"]:
        st.subheader("비용·리스크 민감도")
        show_table(
            [
                {
                    "모델": row["model"],
                    "체결 가정": row["scenario"],
                    "순수익률": f"{row['total_return']:+.2%}",
                    "최대 낙폭": f"{row['max_drawdown']:.2%}",
                    "총비용": f"₩{row['fees'] + row['tax'] + row['slippage']:,.0f}",
                    "체결": row["fills"],
                    "KOSPI 초과": f"{value:+.2%}"
                    if (value := row.get("excess_KOSPI")) is not None
                    else "—",
                    "KOSDAQ 초과": f"{value:+.2%}"
                    if (value := row.get("excess_KOSDAQ")) is not None
                    else "—",
                }
                for row in report["sensitivity"]
            ]
        )
    st.download_button(
        "검증 보고서 JSON",
        json.dumps(report, ensure_ascii=False, indent=2),
        file_name=f"validation-{report['id']}.json",
        mime="application/json",
    )
