"""系统托盘：最小化 / 关闭到托盘、右键菜单打开界面 / 重启服务 / 退出、设置开关。"""

from __future__ import annotations

import pytest

pytest.importorskip("PyQt6")

from PyQt6.QtCore import QEventLoop, QTimer  # noqa: E402
from PyQt6.QtGui import QIcon  # noqa: E402
from PyQt6.QtWidgets import QMessageBox, QSystemTrayIcon  # noqa: E402

from gui import tray as tray_prefs  # noqa: E402
from gui.tray import TrayIcon  # noqa: E402


def _wait(ms: int = 80) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _enable_tray(monkeypatch) -> None:
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))


def _patch_nginx(monkeypatch) -> None:
    import core.nginx_manager as nm

    monkeypatch.setattr(nm.NginxManager, "running", lambda self: False)
    monkeypatch.setattr(nm.NginxManager, "version", lambda self: None)
    monkeypatch.setattr(nm.NginxManager, "installed", lambda self: False)


def _window(sandbox, fake_php, monkeypatch):
    _patch_nginx(monkeypatch)
    from gui.main import MainWindow

    return MainWindow()


def test_minimize_to_tray_preference_roundtrip(sandbox):
    assert tray_prefs.minimize_to_tray_enabled() is True
    tray_prefs.save_minimize_to_tray(False)
    assert tray_prefs.minimize_to_tray_enabled() is False
    tray_prefs.save_minimize_to_tray(True)
    assert tray_prefs.minimize_to_tray_enabled() is True


def test_tray_icon_menu_actions_and_signals(qapp, sandbox):
    tray = TrayIcon(QIcon())
    open_action, restart_action, quit_action = tray.actions()
    assert open_action.text() == "打开界面"
    assert restart_action.text() == "重启服务"
    assert quit_action.text() == "退出"

    got: list[str] = []
    tray.open_requested.connect(lambda: got.append("open"))
    tray.restart_requested.connect(lambda: got.append("restart"))
    tray.quit_requested.connect(lambda: got.append("quit"))
    tray.trigger("open")
    tray.trigger("restart")
    tray.trigger("quit")
    assert got == ["open", "restart", "quit"]

    # 左键单击 / 双击图标都打开界面
    tray._on_activated(QSystemTrayIcon.ActivationReason.Trigger)
    tray._on_activated(QSystemTrayIcon.ActivationReason.DoubleClick)
    assert got == ["open", "restart", "quit", "open", "open"]


def test_minimize_and_close_to_tray_then_reopen(qapp, sandbox, fake_php, monkeypatch):
    _enable_tray(monkeypatch)
    win = _window(sandbox, fake_php, monkeypatch)
    try:
        assert win._tray is not None and win._tray.isVisible()
        win.show()
        _wait(40)
        assert win.isVisible()

        # 最小化 -> 收起到托盘（窗口不可见，进程仍在）
        win.showMinimized()
        _wait(80)
        assert not win.isVisible()

        # 托盘菜单「打开界面」-> 恢复窗口且不再是最小化状态
        win._tray.trigger("open")
        _wait(40)
        assert win.isVisible()
        assert not win.isMinimized()

        # 关闭窗口 -> 同样收起到托盘，不退出
        win.close()
        _wait(40)
        assert not win.isVisible()
        assert win._quitting is False
        assert win._tray.isVisible()

        # 托盘菜单「退出」-> 真正退出并隐藏托盘图标
        win._tray.trigger("quit")
        assert win._quitting is True
        assert not win._tray.isVisible()
    finally:
        win._quitting = True
        if win._tray is not None:
            win._tray.hide()
        win.close()


def test_minimize_to_tray_disabled_keeps_normal_close(qapp, sandbox, fake_php, monkeypatch):
    _enable_tray(monkeypatch)
    tray_prefs.save_minimize_to_tray(False)
    win = _window(sandbox, fake_php, monkeypatch)
    try:
        win.show()
        _wait(40)
        win.showMinimized()
        _wait(80)
        assert win.isMinimized()
        win.close()
        assert win._quitting is True
        assert not win._tray.isVisible()
    finally:
        win._quitting = True
        win.close()


def test_tray_restart_services_action(qapp, sandbox, fake_php, monkeypatch):
    _enable_tray(monkeypatch)
    win = _window(sandbox, fake_php, monkeypatch)
    try:
        calls: list[str] = []
        monkeypatch.setattr(win.site_page.nginx, "installed", lambda: True)
        monkeypatch.setattr(win.site_page.nginx, "reload", lambda: calls.append("reload"))
        monkeypatch.setattr(win.site_page.cgi, "restart_all", lambda: calls.append("cgi") or ["8.3.36"])
        balloons: list[tuple[str, str]] = []
        monkeypatch.setattr(
            win._tray, "show_message", lambda title, body, msecs=4000: balloons.append((title, body))
        )

        win._tray.trigger("restart")
        _wait(120)

        assert calls == ["reload", "cgi"]
        assert balloons and "已重启" in balloons[-1][1]
    finally:
        win._quitting = True
        win.close()


def test_settings_page_tray_switch(qapp, sandbox):
    from gui.settings_page import SettingsPage

    page = SettingsPage()
    assert page.tray_switch.isChecked() is True
    page.tray_switch.click()
    assert tray_prefs.minimize_to_tray_enabled() is False
    assert page.tray_switch.isChecked() is False
    page.refresh()
    assert page.tray_switch.isChecked() is False
    page.tray_switch.click()
    assert tray_prefs.minimize_to_tray_enabled() is True


def test_startup_update_notifications_do_not_popup(qapp, sandbox, fake_php, monkeypatch):
    from core import events, updater

    _patch_nginx(monkeypatch)
    from gui.main import MainWindow

    asked: list = []
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_a, **_kw: asked.append(_a) or QMessageBox.StandardButton.Yes
    )
    win = MainWindow()
    try:
        rel = updater.ReleaseInfo(
            version="9.9.9",
            tag_name="v9.9.9",
            name="v9.9.9",
            notes="",
            published_at="",
            html_url="https://example.com",
        )
        win._on_startup_update_found(rel)
        win._on_startup_update_downloaded(rel)
        assert asked == []
        texts = [e["message"] for e in events.history()[-2:]]
        assert any("9.9.9" in m for m in texts)
    finally:
        win._quitting = True
        win.close()