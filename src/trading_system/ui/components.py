from collections.abc import Sequence

import altair as alt
import streamlit as st

from trading_system.application.demo_dashboard import CurvePoint
from trading_system.application.demo_jobs import (
    BacktestInputs,
    DemoJobs,
    JobKind,
    JobState,
    JobStatus,
    TrainingInputs,
)

ACCENT = "#52C8ED"
KOSPI_COLOR = "#8199C5"
KOSDAQ_COLOR = "#D7A36F"
DRAWDOWN_COLOR = "#EC8295"

type TableRow = dict[str, str | int | float]


def show_table(rows: Sequence[TableRow], *, empty: str = "표시할 예시 데이터가 없습니다.") -> None:
    if rows:
        st.dataframe(list(rows), hide_index=True, width="stretch", height="auto")
    else:
        st.info(empty)


def line_chart(
    rows: Sequence[TableRow],
    *,
    title: str,
    colors: dict[str, str],
    height: int = 230,
    axis_format: str = ".1%",
    filled: bool = False,
) -> None:
    source = alt.Chart({"values": list(rows)})
    x = alt.X("날짜:T", title=None, axis=alt.Axis(format="%m.%d", tickCount=6, grid=False))
    y = alt.Y(
        "값:Q",
        title=None,
        scale=alt.Scale(zero=filled),
        axis=alt.Axis(format=axis_format, tickCount=5),
    )
    series = list(colors)
    tooltip = [
        alt.Tooltip("날짜:T", format="%Y-%m-%d"),
        alt.Tooltip("구분:N"),
        alt.Tooltip("값:Q", title=title, format=axis_format),
    ]
    line = source.mark_line(strokeWidth=2.4).encode(
        x=x,
        y=y,
        color=alt.Color(
            "구분:N",
            scale=alt.Scale(domain=series, range=list(colors.values())),
            legend=alt.Legend(title=None, orient="top", direction="horizontal")
            if len(series) > 1
            else None,
        ),
        tooltip=tooltip,
    )
    chart: alt.Chart | alt.LayerChart = line
    if filled:
        area = source.mark_area(opacity=0.13, color=next(iter(colors.values()))).encode(x=x, y=y)
        chart = area + line

    chart = (
        chart.properties(height=height, description=title)
        .configure_view(stroke=None)
        .configure_axis(
            labelColor="#AAB9CD", labelFontSize=11, gridColor="#213149", domain=False, ticks=False
        )
        .configure_legend(labelColor="#C4D1E1", labelFontSize=11, symbolStrokeWidth=2.5)
    )
    st.altair_chart(chart, width="stretch", theme=None)


def equity_chart(points: Sequence[CurvePoint], *, height: int = 240) -> None:
    if not points:
        return
    base = points[0]
    colors = {"포트폴리오": ACCENT, "KOSPI": KOSPI_COLOR, "KOSDAQ": KOSDAQ_COLOR}
    rows: list[TableRow] = []
    for point in points:
        values = (
            point.equity / base.equity - 1,
            point.kospi / base.kospi - 1,
            point.kosdaq / base.kosdaq - 1,
        )
        rows.extend(
            {"날짜": point.session.isoformat(), "구분": name, "값": value}
            for name, value in zip(colors, values, strict=True)
        )
    line_chart(rows, title="누적 수익률", colors=colors, height=height)


def job_panel(
    jobs: DemoJobs,
    kind: JobKind,
    inputs: BacktestInputs | TrainingInputs | None = None,
) -> JobState:
    on_entry = jobs.get(kind)
    was_running = on_entry.status is JobStatus.RUNNING

    @st.fragment(run_every=0.4 if was_running else None)
    def controls() -> None:
        current = jobs.get(kind)
        running = current.status is JobStatus.RUNNING
        if was_running and not running:
            st.rerun()

        start_column, stop_column, _ = st.columns([1.2, 1.05, 3])
        if start_column.button("예시 실행", key=f"{kind}-start", disabled=running, type="primary"):
            jobs.start(kind, inputs)
            st.rerun()
        if stop_column.button("중지", key=f"{kind}-stop", disabled=not running):
            jobs.stop(kind)
            st.rerun()

        if current.status is not JobStatus.IDLE:
            st.progress(current.progress, text=f"Mock · {current.status} · {current.progress}%")

    controls()
    return on_entry
