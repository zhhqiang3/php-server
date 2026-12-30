"""主窗口与外观：主题/字体切换、各页签刷新。"""

from __future__ import annotations

import pytest

pytest.importorskip("PyQt6")

from core.paths import load_config  # noqa: E402
from gui.appearance import (  # noqa: E402
    THEMES,
    apply_appearance,
    current_font_size,
    current_theme,
    save_appearance,
)


def test_theme_and_font_roundtrip(sandbox):
    save_appearance("深色", 14)
    assert current_theme() == "深色"
    assert current_font_size() == 14
    save_appearance("浅色", 10)
    assert current_theme() == "浅色"


def test_apply_appearance_sets_font(qapp, sandbox):
    apply_appearance(qapp, theme="深色", font_size=16)
    assert qapp.font().pointSize() == 16


def test_apply_appearance_reads_config(qapp, sandbox):
    save_appearance("浅色", 12)
    apply_appearance(qapp)
    assert qapp.font().pointSize() == 12


def test_theme_names_cover_system(qapp, sandbox):
    assert "跟随系统" in THEMES
    assert "深色" in THEMES
    assert "浅色" in THEMES


def test_main_window_builds(qapp, sandbox, fake_php, monkeypatch):
    """主窗口能构建，且七个页签都在。"""
    import core.nginx_manager as nm

    monkeypatch.setattr(nm.NginxManager, "running", lambda self: False)
    monkeypatch.setattr(nm.NginxManager, "version", lambda self: None)
    monkeypatch.setattr(nm.NginxManager, "installed", lambda self: False)

    from gui.main import MainWindow

    win = MainWindow()
    tabs = win.tabs  # 品牌条入窗后，centralWidget 是包装容器，页签在 win.tabs
    assert tabs.count() == 8
    titles = [tabs.tabText(i) for i in range(tabs.count())]
    assert titles == ["首页", "站点", "PHP", "php.ini", "Nginx", "Hosts", "日志", "设置"]


def test_no_button_text_contains_ellipsis(qapp, sandbox, fake_php, monkeypatch):
    """逐页巡检：主窗口所有页签里的按钮（含卡片链接动作）文案都不带省略号。"""
    from PyQt6.QtWidgets import QAbstractButton, QLabel

    import core.nginx_manager as nm

    monkeypatch.setattr(nm.NginxManager, "running", lambda self: False)
    monkeypatch.setattr(nm.NginxManager, "version", lambda self: None)
    monkeypatch.setattr(nm.NginxManager, "installed", lambda self: False)

    from gui.main import MainWindow

    win = MainWindow()
    offenders: list[str] = []
    tabs = win.tabs
    for i in range(tabs.count()):
        tabs.setCurrentIndex(i)
        qapp.processEvents()
        page = tabs.widget(i)
        if page is None:
            continue
        widgets = list(page.findChildren(QAbstractButton)) + [
            lbl for lbl in page.findChildren(QLabel) if lbl.objectName() == "linkAction"
        ]
        for widget in widgets:
            text = widget.text() if hasattr(widget, "text") else ""
            if "…" in text or "..." in text:
                offenders.append(f"tab{i}:{type(widget).__name__}:{text}")
    assert not offenders, f"按钮文案带了省略号: {offenders}"


def test_ini_tab_hidden_by_default(qapp, sandbox, fake_php, monkeypatch):
    """php.ini 页默认不显示，只从 PHP 列表进入。"""
    import core.nginx_manager as nm

    monkeypatch.setattr(nm.NginxManager, "running", lambda self: False)
    monkeypatch.setattr(nm.NginxManager, "version", lambda self: None)
    monkeypatch.setattr(nm.NginxManager, "installed", lambda self: False)

    from gui.main import MainWindow

    win = MainWindow()
    tabs = win.tabs  # 品牌条入窗后，centralWidget 是包装容器，页签在 win.tabs
    ini_idx = win._index_of(tabs, win.ini_page)
    assert ini_idx >= 0
    assert tabs.isTabVisible(ini_idx) is False
    # 可见页签里没有 php.ini
    visible = [tabs.tabText(i) for i in range(tabs.count()) if tabs.isTabVisible(i)]
    assert "php.ini" not in visible


def test_view_ini_navigates_to_ini_page(qapp, sandbox, fake_php, monkeypatch):
    """PHP 列表点「查看配置」跳到 php.ini 页并定位版本。"""
    import core.nginx_manager as nm

    monkeypatch.setattr(nm.NginxManager, "running", lambda self: False)
    monkeypatch.setattr(nm.NginxManager, "version", lambda self: None)
    monkeypatch.setattr(nm.NginxManager, "installed", lambda self: False)

    from gui.main import MainWindow

    win = MainWindow()
    tabs = win.tabs  # 品牌条入窗后，centralWidget 是包装容器，页签在 win.tabs
    win.show_ini("8.4.27")
    assert tabs.currentIndex() == win._index_of(tabs, win.ini_page)
    assert win.ini_page.version.currentText() == "8.4.27"


def test_ini_back_returns_to_php(qapp, sandbox, fake_php, monkeypatch):
    import core.nginx_manager as nm

    monkeypatch.setattr(nm.NginxManager, "running", lambda self: False)
    monkeypatch.setattr(nm.NginxManager, "version", lambda self: None)
    monkeypatch.setattr(nm.NginxManager, "installed", lambda self: False)

    from gui.main import MainWindow

    win = MainWindow()
    tabs = win.tabs  # 品牌条入窗后，centralWidget 是包装容器，页签在 win.tabs
    win.show_ini("8.4.27")
    win.show_php()
    assert tabs.currentIndex() == win._index_of(tabs, win.php_page)


def test_main_window_switch_theme(qapp, sandbox, fake_php, monkeypatch):
    from PyQt6.QtCore import QEventLoop, QTimer

    import core.nginx_manager as nm

    monkeypatch.setattr(nm.NginxManager, "running", lambda self: False)
    monkeypatch.setattr(nm.NginxManager, "version", lambda self: None)
    monkeypatch.setattr(nm.NginxManager, "installed", lambda self: False)

    from gui.main import MainWindow

    win = MainWindow()
    win._set_theme("深色")
    # 主题切换走「应用中…」过渡：跑事件循环直到延迟回调完成
    loop = QEventLoop()
    QTimer.singleShot(win.settings_page.BUSY_DELAY_MS + 100, loop.quit)
    loop.exec()
    assert load_config()["ui"]["theme"] == "深色"

    win._set_font_size(14)
    loop = QEventLoop()
    QTimer.singleShot(100, loop.quit)
    loop.exec()
    assert load_config()["ui"]["font_size"] == 14


def _main_window(sandbox, fake_php, monkeypatch):
    import core.nginx_manager as nm

    monkeypatch.setattr(nm.NginxManager, "running", lambda self: False)
    monkeypatch.setattr(nm.NginxManager, "version", lambda self: None)
    monkeypatch.setattr(nm.NginxManager, "installed", lambda self: False)

    from gui.main import MainWindow

    return MainWindow()


def test_status_bar_syncs_runtime_state(qapp, sandbox, fake_php, monkeypatch):
    """Nginx 状态变化后 _sync 会刷新左下角文字与状态点，且有轮询兜底。"""
    win = _main_window(sandbox, fake_php, monkeypatch)
    assert win._status_timer.isActive() and win._status_timer.interval() == 2000

    win.site_page.nginx.running = lambda: False
    win._sync()
    assert win._sb_nginx.text() == "Nginx 未运行"
    assert win._sb_nginx_dot.property("kind") == "gray"

    win.site_page.nginx.running = lambda: True
    win._sync()
    assert win._sb_nginx.text() == "Nginx 运行中"
    assert win._sb_nginx_dot.property("kind") == "green"


def test_status_php_switcher(qapp, sandbox, fake_php, monkeypatch):
    """左下角 PHP 状态可切换已安装版本，切换后状态栏立即更新。"""
    win = _main_window(sandbox, fake_php, monkeypatch)
    assert "点击切换" in win._sb_php.text()

    win._switch_php("8.3.36")
    assert win.php_page.mgr.active() == "8.3.36"
    assert "8.3.36" in win._sb_php.text()
    assert "8.3.36" in win.php_page.active.text()


def test_settings_tab_replaces_menubar_and_topbar(qapp, sandbox, fake_php, monkeypatch):
    """去掉顶部菜单栏与品牌描述行后，「设置」作为独立页签位于「日志」之后。"""
    win = _main_window(sandbox, fake_php, monkeypatch)
    assert len(win.menuBar().actions()) == 0
    visible = [win.tabs.tabText(i) for i in range(win.tabs.count()) if win.tabs.isTabVisible(i)]
    assert visible == ["首页", "站点", "PHP", "Nginx", "Hosts", "日志", "设置"]

    page = win.settings_page
    win.tabs.setCurrentWidget(page)
    page._theme_buttons["深色"].click()
    from PyQt6.QtCore import QEventLoop, QTimer

    loop = QEventLoop()
    QTimer.singleShot(page.BUSY_DELAY_MS + 100, loop.quit)
    loop.exec()
    assert load_config()["ui"]["theme"] == "深色"
    assert page._theme_buttons["深色"].property("role") == "primary"

    page.set_font_size(10)
    page._font_inc_btn.click()
    assert load_config()["ui"]["font_size"] == 11
    assert page._font_label.text() == "11 pt"

    page._font_dec_btn.click()
    assert load_config()["ui"]["font_size"] == 10

    page._font_inc_btn.click()
    page._font_reset_btn.click()
    assert load_config()["ui"]["font_size"] == 10

    win.show()
    assert win.isVisible()
    page.quit_btn.click()
    assert not win.isVisible()
