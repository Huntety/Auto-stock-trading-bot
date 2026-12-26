"""Windows executable entry point for the dashboard."""

import argparse
import asyncio
import ctypes
import os
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from time import monotonic, sleep

import webview
from streamlit import config
from streamlit.web.bootstrap import load_config_options
from streamlit.web.server.server import Server

from trading_system.application.cli import main as operations_main

TITLE = "국내 주식 트레이딩"
RESOURCE_ROOT = Path(__file__).resolve().parent
type Ready = tuple[asyncio.AbstractEventLoop, Server, int]


async def serve(started: Queue[Ready | BaseException]) -> None:
    try:
        server = Server(str(RESOURCE_ROOT / "dashboard.py"), is_hello=False)
        await server.start()
    except (Exception, SystemExit) as error:
        started.put(error)
        return
    started.put((asyncio.get_running_loop(), server, int(config.get_option("server.port"))))
    await server.stopped


def click_control(window: webview.Window, selector: str, text: str) -> bool:
    return bool(
        window.evaluate_js(
            "(() => {const item = Array.from("
            f"document.querySelectorAll('{selector}'))"
            f".find(control => control.innerText.trim() === '{text}' && !control.disabled);"
            "if (!item) return false; item.click(); return true;})()"
        )
    )


def verify_models(window: webview.Window, report: Path) -> None:
    controls = (
        ("label", "모델 학습", ""),
        ("button", "모델 학습 시작", "저장된 실험 모델과 검증 결과"),
        ("label", "예측 모니터", "실험 모델 저장 완료"),
        ("button", "예측 실행 및 저장", "규칙 기반 시장 국면"),
    )
    deadline = monotonic() + 60
    step = 0
    while monotonic() < deadline:
        if step < len(controls):
            selector, text, ready = controls[step]
            if not ready or window.evaluate_js(f"document.body.innerText.includes('{ready}')"):
                step += int(click_control(window, selector, text))
        elif window.evaluate_js("document.body.innerText.includes('예측 저장 완료')"):
            report.write_text(
                "PASS: WebView2 trained LightGBM and saved predictions from the saved model.\n",
                encoding="utf-8",
            )
            return
        sleep(0.25)
    page_text = window.evaluate_js("document.body.innerText.slice(0, 3500)")
    raise RuntimeError(f"WebView2 모델 학습·예측 확인 실패. 단계 {step}\n{page_text}")


def verify_backtest(window: webview.Window, report: Path) -> None:
    deadline = monotonic() + 45
    opened = started = False
    while monotonic() < deadline:
        if not opened:
            opened = click_control(window, "label", "백테스트")
        elif not started:
            started = click_control(window, "button", "백테스트 실행")
        elif window.evaluate_js(
            "document.body.innerText.includes('백테스트 저장 완료') && "
            "document.body.innerText.includes('주문·체결 내역') && "
            "document.body.innerText.includes('총 거래비용') && "
            "Boolean(document.querySelector('.vega-embed canvas, .vega-embed svg'))"
        ):
            report.write_text(
                "PASS: WebView2 ran the backtest, saved its report and rendered trading costs.\n",
                encoding="utf-8",
            )
            return
        sleep(0.25)
    page_text = window.evaluate_js("document.body.innerText.slice(0, 3500)")
    raise RuntimeError(f"WebView2 백테스트 확인 실패.\n{page_text}")


def verify_validation(window: webview.Window, report: Path) -> None:
    deadline = monotonic() + 55
    opened = started = False
    while monotonic() < deadline:
        if not opened:
            opened = click_control(window, "label", "검증·비교")
        elif not started:
            started = click_control(window, "button", "검증 실행")
        elif window.evaluate_js(
            "document.body.innerText.includes('검증 보고서 저장 완료') && "
            "document.body.innerText.includes('모델·벤치마크 성능') && "
            "document.body.innerText.includes('폴드와 라벨 제외') && "
            "Boolean(document.querySelector('.vega-embed canvas, .vega-embed svg'))"
        ):
            report.write_text(
                "PASS: WebView2 validated walk-forward folds and rendered model comparisons.\n",
                encoding="utf-8",
            )
            return
        sleep(0.25)
    page_text = window.evaluate_js("document.body.innerText.slice(0, 3500)")
    raise RuntimeError(f"WebView2 모델 검증 확인 실패.\n{page_text}")


def verify_paper(window: webview.Window, report: Path, *, restored: bool) -> None:
    controls = [("label", "모의투자", "")]
    if not restored:
        controls.extend(
            (
                ("button", "가상 호가 적용", "가상 계좌"),
                ("button", "가상 주문 전송", "가상 호가 저장 완료"),
            )
        )
    controls.append(
        ("button", "원장 대조", "가상 체결 내역" if restored else "주문과 잔고 저장 완료")
    )
    deadline = monotonic() + 55
    step = 0
    while monotonic() < deadline:
        if step < len(controls):
            selector, label, ready = controls[step]
            if not ready or window.evaluate_js(f"document.body.innerText.includes('{ready}')"):
                step += int(click_control(window, selector, label))
        elif window.evaluate_js(
            "document.body.innerText.includes('저장 복구 확인 · 체결 1건 · 보유 1종목')"
        ):
            report.write_text("PASS: Paper account ledger and positions agree.\n", encoding="utf-8")
            return
        sleep(0.25)
    page_text = window.evaluate_js("document.body.innerText.slice(0, 3500)")
    raise RuntimeError(f"WebView2 모의 계좌 확인 실패. 단계 {step}\n{page_text}")


def verify_live(window: webview.Window, report: Path) -> None:
    deadline = monotonic() + 45
    opened = stopped = False
    while monotonic() < deadline:
        if not opened:
            opened = click_control(window, "label", "실전 거래")
        elif not stopped:
            stopped = click_control(window, "button", "비상 신규 주문 중지")
        elif window.evaluate_js(
            "document.body.innerText.includes('비상 신규 주문 중지가 저장되었습니다') && "
            "Array.from(document.querySelectorAll('button')).some("
            "b => b.innerText.trim() === '자동매매 활성화' && b.disabled)"
        ):
            report.write_text(
                "PASS: Live write controls stayed locked and stop persisted.\n", encoding="utf-8"
            )
            return
        sleep(0.25)
    raise RuntimeError("WebView2 실전 주문 잠금·비상 중지 확인 실패.")


def verify_advanced(window: webview.Window, report: Path) -> None:
    opened = started = False
    deadline = monotonic() + 65
    while monotonic() < deadline:
        if not opened:
            opened = click_control(window, "label", "검증·비교")
        elif not started:
            ready = window.evaluate_js("document.body.innerText.includes('고급 모델 학습 반복')")
            if ready:
                started = click_control(window, "button", "검증 실행")
            else:
                window.evaluate_js(
                    "(() => {"
                    "const field = Array.from("
                    "document.querySelectorAll('[data-testid=stCheckbox]'))"
                    ".find(node => node.innerText.includes('고급 모델·PPO 비교'));"
                    "const control = field?.querySelector('input[type=checkbox]');"
                    "if (control && !control.checked && !control.disabled) control.click();"
                    "})()"
                )
        elif window.evaluate_js(
            "document.body.innerText.includes('검증 보고서 저장 완료') && "
            "document.body.innerText.includes('고급 실험') && "
            "Boolean(document.querySelector('.vega-embed canvas, .vega-embed svg'))"
        ):
            report.write_text(
                "PASS: Advanced model study ran and saved its report.\n", encoding="utf-8"
            )
            return
        sleep(0.25)
    page_text = window.evaluate_js("document.body.innerText.slice(0, 3500)")
    raise RuntimeError(f"WebView2 고급 모델 검증 실패. {opened=}, {started=}\n{page_text}")


def verify_window(window: webview.Window, report: Path) -> None:
    try:
        if not window.events.loaded.wait(timeout=25):
            raise RuntimeError("내장 WebView에 화면을 불러오지 못했습니다.")
        if os.environ.get("STOCK_TRADING_SMOKE_MODELS") == "1":
            verify_models(window, report)
            return
        if os.environ.get("STOCK_TRADING_SMOKE_BACKTEST") == "1":
            verify_backtest(window, report)
            return
        if os.environ.get("STOCK_TRADING_SMOKE_VALIDATION") == "1":
            verify_validation(window, report)
            return
        paper_mode = os.environ.get("STOCK_TRADING_SMOKE_PAPER")
        if paper_mode in ("1", "restore"):
            verify_paper(window, report, restored=paper_mode == "restore")
            return
        if os.environ.get("STOCK_TRADING_SMOKE_LIVE") == "1":
            verify_live(window, report)
            return
        if os.environ.get("STOCK_TRADING_SMOKE_ADVANCED") == "1":
            verify_advanced(window, report)
            return
        deadline = monotonic() + 45
        opened_data = False
        universe_mode = os.environ.get("STOCK_TRADING_SMOKE_UNIVERSE") == "1"
        research_mode = os.environ.get("STOCK_TRADING_SMOKE_RESEARCH") == "1"
        navigation = "종목 유니버스" if universe_mode else "데이터 관리"
        if research_mode:
            navigation = "특징 분석"
        research_step = 0
        expected_chart = os.environ.get("STOCK_TRADING_SMOKE_EXPECT_DATA") == "1"
        overview_mode = os.environ.get("STOCK_TRADING_SMOKE_OVERVIEW") == "1"
        while monotonic() < deadline:
            if opened_data:
                if research_mode:
                    if research_step < 2:
                        target = (
                            "불러온 일봉 미리보기" if research_step == 0 else "특징과 라벨 계산"
                        )
                        selector = "label" if research_step == 0 else "button"
                        pressed = window.evaluate_js(
                            "(() => {const item = Array.from("
                            f"document.querySelectorAll('{selector}'))"
                            f".find(control => control.innerText.trim() === '{target}');"
                            "if (!item) return false; item.click(); return true;})()"
                        )
                        research_step += int(bool(pressed))
                    elif window.evaluate_js(
                        "document.body.innerText.includes('절대수익률 라벨') && "
                        "document.body.innerText.includes('정답 라벨') && "
                        "Boolean(document.querySelector('.vega-embed canvas, .vega-embed svg'))"
                    ):
                        report.write_text(
                            "PASS: WebView2 calculated real-series features and labels.\n"
                        )
                        return
                    sleep(0.25)
                    continue
                if universe_mode:
                    rendered_universe = window.evaluate_js(
                        "document.body.innerText.includes('저장된 월별 결과') && "
                        "document.body.innerText.includes('KOSPI 편입') && "
                        "document.body.innerText.includes('종목 검색')"
                    )
                    if rendered_universe:
                        report.write_text("PASS: WebView2 rendered the saved monthly universe.\n")
                        return
                    sleep(0.25)
                    continue
                has_data_screen = window.evaluate_js(
                    "document.body.innerText.includes('실제 시장 데이터') && "
                    "document.body.innerText.includes('저장된 데이터')"
                )
                has_chart = not expected_chart or window.evaluate_js(
                    "Boolean(document.querySelector('.vega-embed canvas, .vega-embed svg'))"
                )
                if has_data_screen and has_chart:
                    report.write_text(
                        "PASS: WebView2 rendered the dashboard and Toss data manager.\n"
                    )
                    return
                sleep(0.25)
                continue
            rendered = window.evaluate_js(
                "document.body.innerText.includes('실제 시장 데이터') && "
                "document.body.innerText.includes('종목 시세') && "
                "document.body.innerText.includes('자동 수집')"
            )
            if rendered:
                if overview_mode:
                    real_series = window.evaluate_js(
                        "document.body.innerText.includes('첫 거래일 종가 기준') && "
                        "document.body.innerText.includes('KOSDAQ') && "
                        "document.querySelectorAll('.vega-embed canvas, .vega-embed svg')"
                        ".length >= 2"
                    )
                    if real_series:
                        report.write_text("PASS: WebView2 rendered saved market data.\n")
                        return
                    sleep(0.25)
                    continue
                opened_data = bool(
                    window.evaluate_js(
                        "(() => {const item = Array.from(document.querySelectorAll('label'))"
                        f".find(label => label.innerText.trim() === '{navigation}');"
                        "if (!item) return false; item.click(); return true;})()"
                    )
                )
            sleep(0.25)
        page_text = window.evaluate_js("document.body.innerText.slice(0, 3500)")
        raise RuntimeError(f"WebView2 렌더링 확인 실패. 화면의 메시지\n{page_text}")
    except Exception as error:
        report.write_text(f"FAIL: {error}\n", encoding="utf-8")
    finally:
        window.destroy()


def launch(smoke_report: Path | None) -> int:
    executable = Path(sys.executable).resolve()
    home = RESOURCE_ROOT
    if getattr(sys, "frozen", False):
        home = executable.parent
        if home.name.lower() == "dist" and (home.parent / "configs/config.yaml").is_file():
            home = home.parent
    external_config = home / "configs/config.yaml"
    config_path = external_config
    os.environ["STOCK_TRADING_HOME"] = str(home)
    if not external_config.is_file():
        config_path = RESOURCE_ROOT / "configs/config.yaml"
        os.environ.setdefault("STOCK_TRADING_DATA_ROOT", str(home / "data"))
    os.environ["STOCK_TRADING_CONFIG"] = str(config_path)
    os.chdir(RESOURCE_ROOT)
    load_config_options(
        {
            "global_developmentMode": False,
            "server_address": "127.0.0.1",
            "server_port": 0,
            "server_headless": True,
            "server_fileWatcherType": "none",
            "browser_gatherUsageStats": False,
        }
    )
    started: Queue[Ready | BaseException] = Queue(maxsize=1)
    worker = Thread(target=lambda: asyncio.run(serve(started)), daemon=True)
    worker.start()
    try:
        result = started.get(timeout=20)
    except Empty as error:
        raise RuntimeError("로컬 대시보드 시작 시간이 초과되었습니다.") from error
    if isinstance(result, BaseException):
        raise RuntimeError(f"로컬 대시보드를 시작할 수 없습니다. {result}") from result

    loop, server, port = result
    try:
        window = webview.create_window(
            TITLE,
            url=f"http://127.0.0.1:{port}",
            width=1370,
            height=910,
            min_size=(860, 600),
            background_color="#0B111C",
            hidden=smoke_report is not None,
        )
        if smoke_report is None:
            webview.start(gui="edgechromium")
            return 0
        webview.start(verify_window, (window, smoke_report), gui="edgechromium")
        return 0 if smoke_report.read_text(encoding="utf-8").startswith("PASS") else 1
    finally:
        if loop.is_running():
            loop.call_soon_threadsafe(server.stop)
            worker.join(timeout=5)


def main() -> int:
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--smoke-test", type=Path, metavar="REPORT")
    modes.add_argument("--operations", nargs=argparse.REMAINDER)

    args = parser.parse_args()
    if args.operations is not None:
        return operations_main(args.operations)
    report = args.smoke_test.resolve() if args.smoke_test else None
    try:
        return launch(report)
    except Exception as error:
        if report is not None:
            report.write_text(f"FAIL: {error}\n", encoding="utf-8")
        else:
            ctypes.windll.user32.MessageBoxW(None, str(error), TITLE, 0x10)
        return 1


if __name__ == "__main__":
    # PyInstaller's windowed bootloader leaves these streams unset.
    if sys.stdout is None or sys.stderr is None:
        with (
            open(os.devnull, "w", encoding="utf-8") as sink,
            redirect_stdout(sink),
            redirect_stderr(sink),
        ):
            raise SystemExit(main())
    raise SystemExit(main())
