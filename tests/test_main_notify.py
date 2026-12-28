"""主窗口通知出口与防火墙预检：启动静默期不弹气泡、同内容去重、用户操作照常弹。"""

from __future__ import annotations

import time
import types

import pytest

pytest.importorskip("PyQt6")


def _window(sandbox, fake_php, monkeypatch):
    import core.nginx_manager as nm

    monkeypatch.setattr(nm.NginxManager, "running", lambda self: False)
    monkeypatch.setattr(nm.NginxManager, "version", lambda self: None)
    monkeypatch.setattr(nm.NginxManager, "installed", lambda self: False)

    from gui.main import MainWindow

    return MainWindow()


def _fake_tray(win, balloons: list) -> None:
    win._tray = types.SimpleNamespace(
        show_message=lambda title, body, msecs=4000: balloons.append((title, body, msecs)),
        isVisible=lambda: True,
        hide=lambda: None,
        retranslate=lambda lang=None: None,
    )


def test_startup_notification_suppressed_in_quiet_window(qapp, sandbox, fake_php, monkeypatch):
    from core import events

    win = _window(sandbox, fake_php, monkeypatch)
    try:
        balloons: list = []
        _fake_tray(win, balloons)
        win._shown_at = time.monotonic()

        assert win._notify("上次更新未完成", "详情", 8000, key="update-result", startup=True) is False
        assert balloons == []
        # 被抑制的通知不丢：仍进事件流
        assert any("详情" in e["message"] for e in events.history()[-5:])
    finally:
        win._quitting = True
        win.close()


def test_user_initiated_notification_is_not_suppressed(qapp, sandbox, fake_php, monkeypatch):
    win = _window(sandbox, fake_php, monkeypatch)
    try:
        balloons: list = []
        _fake_tray(win, balloons)
        win._shown_at = time.monotonic()  # 仍在静默期内

        assert win._notify("岚栈", "服务已重启") is True
        assert balloons == [("岚栈", "服务已重启", 5000)]
    finally:
        win._quitting = True
        win.close()


def test_same_notification_not_repeated_within_window(qapp, sandbox, fake_php, monkeypatch):
    win = _window(sandbox, fake_php, monkeypatch)
    try:
        balloons: list = []
        _fake_tray(win, balloons)
        win._shown_at = time.monotonic() - (win.QUIET_SECONDS + 1)

        assert win._notify("守护", "php-cgi 反复崩溃", key="watchdog:x") is True
        assert win._notify("守护", "php-cgi 反复崩溃", key="watchdog:x") is False
        assert len(balloons) == 1

        # 超过去重窗口后允许再弹一次
        win._notify_seen["watchdog:x"] = time.monotonic() - (win.NOTIFY_DEDUPE_SECONDS + 1)
        assert win._notify("守护", "php-cgi 反复崩溃", key="watchdog:x") is True
        assert len(balloons) == 2
    finally:
        win._quitting = True
        win.close()


def test_notify_without_tray_falls_back_to_status_bar(qapp, sandbox, fake_php, monkeypatch):
    win = _window(sandbox, fake_php, monkeypatch)
    try:
        win._tray = None
        win._shown_at = time.monotonic() - (win.QUIET_SECONDS + 1)

        assert win._notify("标题", "正文") is False
        assert "正文" in win.statusBar().currentMessage()
    finally:
        win._quitting = True
        win.close()


def test_firewall_missing_lights_home_banner(qapp, sandbox, fake_php, monkeypatch):
    from core import events

    win = _window(sandbox, fake_php, monkeypatch)
    try:
        assert win.home_page.firewall_banner.isHidden() is True
        win._on_firewall_missing(["C:/nginx/nginx.exe", "D:/php/php-cgi.exe"])

        assert win.home_page.firewall_banner.isHidden() is False
        assert any(
            e["level"] == "WARN" and "nginx.exe" in e["message"] for e in events.history()[-5:]
        )

        # 重复检测到缺失项不会重复播报，横幅保持点亮
        before = len(events.history())
        win._on_firewall_missing(["C:/nginx/nginx.exe"])
        assert win.home_page.firewall_banner.isHidden() is False
        assert any("nginx.exe" in e["message"] for e in events.history()[before:])
    finally:
        win._quitting = True
        win.close()
