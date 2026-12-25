from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import lightgbm as lgb
import streamlit as st

from trading_system.application.market_models import benchmark_bars, regime_dates, rule_regime
from trading_system.application.model_service import ModelService
from trading_system.data.model_store import ResearchBundle, research_bundles
from trading_system.data.types import KST, DataError
from trading_system.domain.market import Market
from trading_system.domain.research import Regime
from trading_system.ui.components import TableRow, show_table

ERRORS = (DataError, OSError, ValueError, lgb.basic.LightGBMError)
REGIME_NAMES = {Regime.UP: "상승", Regime.SIDEWAYS: "횡보", Regime.DOWN: "하락"}


def version_label(model: dict[str, Any]) -> str:
    scenario = "종목 순위·수익률" if model["family"] == "stocks" else model["source"]["market"]
    return f"{scenario} · {str(model['created_at'])[:16]} UTC · {model['id'][:8]}"


def bundle_label(bundle: ResearchBundle) -> str:
    return bundle.label


def model_training_screen(service: ModelService, horizons: tuple[int, ...]) -> None:
    st.markdown(":blue-badge[연구 모델]")
    choice = st.radio(
        "학습 대상", ("종목 순위·수익률", "시장 국면 Logistic Regression"), horizontal=True
    )
    bundle = None
    today = datetime.now(KST).date()
    if choice == "종목 순위·수익률":
        bundles = research_bundles(service.root, training_only=True)
        bundle = st.selectbox(
            "검증된 특징·라벨 자료", bundles, format_func=bundle_label, disabled=not bundles
        )
        if not bundles:
            st.info("학습에 사용할 검증 자료가 없습니다. 특징 분석에서 검증 자료를 저장하세요.")
        st.caption(
            f"{service.policy.rank_horizon}일 LambdaRank · "
            f"절대수익률 {' / '.join(map(str, horizons))}거래일"
        )
        valid = bundle is not None
    else:
        market = Market(st.selectbox("시장", tuple(Market)))
        left, right = st.columns(2)
        start = left.date_input("학습 시작일", today - timedelta(days=365), max_value=today)
        end = right.date_input("학습 종료일", today, max_value=today)
        st.caption(
            f"KST 18:00까지 수집된 지수 일봉으로 {service.policy.regime_horizon}거래일 "
            "후의 상승·횡보·하락을 학습합니다."
        )
        valid = isinstance(start, date) and isinstance(end, date) and start <= end

    if st.button("모델 학습 시작", key="model-train", disabled=not valid, type="primary"):
        try:
            with st.spinner("거래일을 분리하고 모델을 학습하는 중입니다."):
                if bundle is not None:
                    result = service.train_stocks(bundle, horizons)
                elif isinstance(start, date) and isinstance(end, date):
                    result = service.train_market(market, start, end, as_of=datetime.now(UTC))
                else:
                    raise DataError("학습 기간 또는 특징 자료를 선택하세요.")
        except ERRORS as error:
            st.error(str(error))
        else:
            st.success(f"실험 모델 저장 완료 · {result['id'][:8]}")

    st.subheader("저장된 실험 모델과 검증 결과")
    versions = service.store.manifests("experiments")
    if not versions:
        st.caption("저장된 모델 버전이 없습니다.")
        return
    selected = st.selectbox("평가를 볼 모델 버전", versions, format_func=version_label)
    if selected is None:
        return
    records: list[TableRow] = []
    for part in selected["parts"].values():
        split = part["split"]
        for metric, value in part["metrics"].items():
            records.append(
                {
                    "모델": part["label"],
                    "지표": metric,
                    "값": round(value, 6),
                    "학습 거래일": split["train_days"],
                    "검증 거래일": split["test_days"],
                    "제외 행": split["purged_rows"],
                }
            )
    show_table(records)
    st.caption(f"{selected['predict_after']} 이후 거래일부터 이 버전으로 예측할 수 있습니다.")
    with st.expander("데이터·특징·설정 이력"):
        st.json(selected, expanded=False)


def market_rules(service: ModelService) -> None:
    st.subheader("규칙 기반 시장 국면")
    st.caption("지수 종가 20거래일 변화율과 연율화 변동성")
    records: list[TableRow] = []
    for market in Market:
        try:
            data = rule_regime(
                benchmark_bars(service.root, market), service.policy, datetime.now(UTC)
            )
        except ERRORS as error:
            st.warning(f"{market.value} 지수 자료를 확인하세요. {error}")
            continue
        if data:
            records.append(
                {
                    "시장": market.value,
                    "지수 기준일": str(data["session"]),
                    "국면": REGIME_NAMES[data["regime"]],
                    "위험도": data["risk"],
                    "20일 수익률": f"{data['return_20d']:+.2%}",
                    "변동성": f"{data['volatility']:.2%}",
                }
            )
    show_table(records, empty="규칙 계산에는 KOSPI 또는 KOSDAQ 지수 일봉 21개가 필요합니다.")


def prediction_monitor_screen(service: ModelService) -> None:
    st.markdown(":blue-badge[연구 예측]")
    market_rules(service)
    st.subheader("모델 버전으로 예측")
    versions = service.store.manifests("experiments")
    version = st.selectbox(
        "예측 모델 버전", versions, format_func=version_label, disabled=not versions
    )
    if version is None:
        st.info("모델 학습에서 실험 버전을 먼저 저장하세요.")
        return
    after = date.fromisoformat(version["predict_after"])
    chosen_bundle = None
    days: list[date] = []
    try:
        if version["family"] == "stocks":
            source = version["source"]
            bundles = [
                bundle
                for bundle in research_bundles(service.root, training_only=False)
                if bundle.end > after
                and bundle.price_basis.value == source["price_basis"]
                and bundle.signal_time.isoformat() == source["signal_time_kst"]
            ]
            chosen_bundle = st.selectbox(
                "예측 특징 자료", bundles, format_func=bundle_label, disabled=not bundles
            )
            if chosen_bundle is not None:
                days = chosen_bundle.sessions(after=after)
                if chosen_bundle.price_preview or not chosen_bundle.verified_universe:
                    st.caption("미리보기 자료 · 종목별 점수와 수익률 실험")
        else:
            market = Market(version["source"]["market"])
            signal_time = time.fromisoformat(version["source"]["signal_time_kst"])
            days = sorted(
                regime_dates(
                    benchmark_bars(service.root, market),
                    datetime.now(UTC),
                    after=after,
                    signal_time=signal_time,
                ),
                reverse=True,
            )
    except ERRORS as error:
        st.error(str(error))

    day = st.selectbox("예측 기준 거래일", days, disabled=not days)
    if not days:
        st.info(f"{after} 이후의 호환 특징 자료 또는 시점이 검증된 지수 일봉을 준비하세요.")
    new_id = None
    if st.button("예측 실행 및 저장", key="model-predict", disabled=day is None, type="primary"):
        try:
            if day is None:
                raise DataError("예측 거래일을 선택하세요.")
            with st.spinner("모델을 불러와 예측 중입니다."):
                result = (
                    service.predict_stocks(version["id"], chosen_bundle, day)
                    if chosen_bundle is not None
                    else service.predict_market(version["id"], day, as_of=datetime.now(UTC))
                )
        except ERRORS as error:
            st.error(str(error))
        else:
            new_id = result["id"]
            st.success(f"예측 저장 완료 · {new_id[:8]}")

    st.subheader("저장된 예측")
    history = [
        run for run in service.store.manifests("predictions") if run["model_id"] == version["id"]
    ]
    if not history:
        st.caption("선택한 모델 버전의 예측 기록이 없습니다.")
        return
    by_id = {run["id"]: run for run in history}
    if new_id:
        st.session_state["model-run-history"] = new_id
    selected = st.selectbox(
        "예측 기록",
        list(by_id),
        key="model-run-history",
        format_func=lambda key: f"{by_id[key]['session']} · {key[:8]}",
    )
    if selected is not None:
        render_prediction(by_id[selected])


def render_prediction(run: dict[str, Any]) -> None:
    records: list[TableRow] = []
    if run["family"] == "market":
        for row in run["rows"]:
            probabilities = row["probabilities"]
            records.append(
                {
                    "시장": row["market"],
                    "국면": REGIME_NAMES[Regime(row["regime"])],
                    "위험도": row["risk"],
                    "연율화 변동성": f"{row['volatility']:.2%}",
                    "상승 확률": f"{probabilities['UP']:.2%}",
                    "횡보 확률": f"{probabilities['SIDEWAYS']:.2%}",
                    "하락 확률": f"{probabilities['DOWN']:.2%}",
                }
            )
    else:
        source = run["source"]
        if source["preview"]:
            st.caption("미리보기 자료에서 생성한 예측")
        if not source["complete_universe"]:
            st.caption("유니버스 순위 산출에는 월별 편입 종목 전체의 순위 점수가 필요합니다.")
        horizons = sorted({int(horizon) for row in run["rows"] for horizon in row["returns"]})
        for row in run["rows"]:
            score = row["rank_score"]
            result: TableRow = {
                "종목 코드": row["symbol"],
                "시장": row["market"] or "—",
                "순위 점수": round(score, 6) if score is not None else "—",
                "유니버스 순위": row["rank"] if row["rank"] is not None else "—",
                "상위 비율": f"{row['top_percent']:.1%}" if row["top_percent"] is not None else "—",
            }
            for horizon in horizons:
                value = row["returns"].get(str(horizon))
                result[f"{horizon}일 예상 절대수익률"] = (
                    f"{value:+.2%}" if value is not None else "—"
                )
            records.append(result)
    show_table(records)
