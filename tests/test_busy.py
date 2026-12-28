"""loading 组件：遮罩显示/隐藏、后台线程执行、按钮禁用恢复、忙碌时拒绝重复触发。"""

from __future__ import annotations

import threading
import time

import pytest

pytest.importorskip("PyQt6")

from PyQt6.QtWidgets import QApplication, QPushButton, QWidget  # noqa: E402

from gui.busy import BusyPageMixin, BusyOverlay, BusyRunner  # noqa: E402


class _Host(BusyPageMixin, QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.btn = QPushButton("启动")
        self.applied: list[object] = []
        self.errors: list[str] = []

    def apply(self, payload: object) -> None:
        self.applied.append(payload)

    def on_error(self, message: str) -> None:
        self.errors.append(message)


def _pump(seconds: float = 0.3) -> None:
    app = QApplication.instance()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if app is not None:
            app.processEvents()
        time.sleep(0.01)


def test_run_executes_in_background_then_applies(qapp):
    host = _Host()
    order: list[str] = []

    def work() -> int:
        order.append("work")
        return 42

    assert host.busy_run("正在启动服务…", work, apply=host.apply, buttons=(host.btn,)) is True
    assert host.is_busy is True
    assert host.btn.isEnabled() is False
    assert host.busy_wait(5000) is True

    assert order == ["work"]
    assert host.applied == [42]
    assert host.btn.isEnabled() is True
    assert host.btn.text() == "启动"
    assert host.is_busy is False


def test_overlay_visible_while_busy_and_hidden_after(qapp):
    host = _Host()
    host.resize(420, 320)
    host.show()
    gate = threading.Event()

    def work() -> str:
        gate.wait(5)
        return "done"

    assert host.busy_run("正在重启服务…", work, detail="nginx · php-cgi") is True
    _pump(0.5)

    overlay = host._runner()._overlay
    assert isinstance(overlay, BusyOverlay)
    assert overlay.isVisible() is True
    assert overlay._title == "正在重启服务…"
    assert overlay._detail == "nginx · php-cgi"

    gate.set()
    assert host.busy_wait(5000) is True
    assert overlay.isVisible() is False


def test_second_run_rejected_while_busy(qapp):
    host = _Host()
    gate = threading.Event()
    started = []

    def work() -> None:
        started.append(1)
        gate.wait(5)

    assert host.busy_run("第一次", work) is True
    _pump(0.2)
    assert host.busy_run("第二次", work) is False
    gate.set()
    assert host.busy_wait(5000) is True
    assert started == [1]


def test_error_goes_to_on_error_and_hides_overlay(qapp):
    host = _Host()

    def boom() -> None:
        raise RuntimeError("nginx 启动超时")

    assert host.busy_run("正在启动 Nginx…", boom, apply=host.apply, on_error=host.on_error) is True
    assert host.busy_wait(5000) is True

    assert host.errors == ["nginx 启动超时"]
    assert host.applied == []
    assert host.is_busy is False


def test_run_sync_defers_until_event_loop(qapp):
    host = _Host()
    calls: list[str] = []

    assert host.busy_sync("正在扫描日志文件…", lambda: calls.append("fn"), overlay=False) is True
    # 任务延后执行：此刻还没跑
    assert calls == []
    assert host.busy_wait(5000) is True
    assert calls == ["fn"]


def test_run_sync_overlay_can_be_disabled(qapp):
    host = _Host()
    host.resize(300, 200)
    host.show()

    assert host.busy_sync("短任务", lambda: "ok", buttons=(host.btn,), overlay=False) is True
    # 任务延后一拍执行：此刻按钮已禁用、且内联模式不建遮罩
    assert host._runner()._overlay is None
    assert host.btn.isEnabled() is False

    assert host.busy_wait(5000) is True
    assert host.btn.isEnabled() is True


def test_wait_idle_true_when_nothing_running(qapp):
    runner = BusyRunner(_Host())
    assert runner.is_busy() is False
    assert runner.wait_idle(200) is True
