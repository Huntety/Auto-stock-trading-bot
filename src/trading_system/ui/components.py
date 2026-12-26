from collections.abc import Sequence

import altair as alt
import streamlit as st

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
