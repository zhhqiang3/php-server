"""多语言（20 种常用语言）、全页面国际化与新版设置页测试。"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from core import i18n
from core.locales.en import EN
from core.locales.zh_cn import ZH_CN
from core.paths import load_config


def test_twenty_unique_languages():
    assert len(i18n.LANGUAGES) == 20
    codes = [lang.code for lang in i18n.LANGUAGES]
    assert len(set(codes)) == 20
    assert "zh-CN" in codes
    assert "en" in codes
    assert "ja" in codes


def test_language_persistence_and_fallback(sandbox):
    assert i18n.current_language() == "zh-CN"

    assert i18n.save_language("ja") == "ja"
    assert i18n.current_language() == "ja"
    assert load_config()["ui"]["language"] == "ja"

    assert i18n.save_language("invalid-lang") == "zh-CN"
    assert i18n.current_language() == "zh-CN"


def test_all_twenty_languages_translate_core_keys():
    core_keys = (
        "tab.home",
        "tab.sites",
        "tab.settings",
        "common.save",
        "common.cancel",
        "home.title",
        "settings.title",
        "settings.card.appearance",
        "settings.card.language",
        "settings.lang.title",
    )
    for lang in i18n.LANGUAGES:
        for key in core_keys:
            val = i18n.tr(key, lang.code)
            assert val and val != key


def test_all_gui_translation_keys_exist_in_zh_and_en():
    """静态审计：gui/ 里引用的每一个字面量 i18n.tr key 都必须存在于 ZH_CN 与 EN。"""
    gui_dir = Path(__file__).resolve().parent.parent / "gui"
    pattern = re.compile(r'i18n\.tr\(\s*["\']([a-zA-Z0-9_.-]+)["\']')
    missing_zh: list[str] = []
    missing_en: list[str] = []
    for py_file in sorted(gui_dir.glob("*.py")):
        text = py_file.read_text(encoding="utf-8")
        for key in pattern.findall(text):
            if key not in ZH_CN:
                missing_zh.append(f"{py_file.name}:{key}")
            if key not in EN:
                missing_en.append(f"{py_file.name}:{key}")
    assert not missing_zh, f"Missing in ZH_CN: {missing_zh}"
    assert not missing_en, f"Missing in EN: {missing_en}"


# 按钮文案一律不带省略号（状态文案、占位提示不在此列）
BUTTON_KEYS_WITHOUT_ELLIPSIS = (
    "common.edit",
    "common.browse",
    "home.add_site",
    "settings.update.install_btn",
    "settings.update.install_ready_btn",
    "settings.update.dir_browse",
    "update.dialog.dir_browse",
)


def test_button_labels_have_no_ellipsis():
    """20 种语言里，按钮文案键都不允许出现 … 或 ...。"""
    bad: list[tuple[str, str, str]] = []
    for code, table in i18n.TRANSLATIONS.items():
        for key in BUTTON_KEYS_WITHOUT_ELLIPSIS:
            value = table.get(key, "")
            if "…" in value or "..." in value:
                bad.append((code, key, value))
    assert not bad, f"按钮文案不应带省略号: {bad}"


def test_settings_page_language_switch(qapp, sandbox):
    pytest.importorskip("PyQt6")
    from PyQt6.QtCore import QEventLoop, QTimer

    from gui.settings_page import SettingsPage

    page = SettingsPage()
    assert page.language_combo.count() == 20

    def wait_busy_done():
        """过渡状态由 QTimer.singleShot 触发，跑事件循环直到完成。"""
        loop = QEventLoop()
        QTimer.singleShot(page.BUSY_DELAY_MS + 150, loop.quit)
        loop.exec()

    emitted: list[str] = []
    page.language_changed.connect(emitted.append)

    en_idx = page.language_combo.findData("en")
    assert en_idx >= 0
    page.language_combo.setCurrentIndex(en_idx)

    # 过渡状态立即可见：控件禁用 + 应用中徽标（文案随当前语言 zh-CN）
    assert not page.language_combo.isEnabled()
    assert not page._quick_lang_buttons["en"].isEnabled()
    assert page._lang_busy_badge.text() == i18n.tr("settings.lang.applying")
    wait_busy_done()

    assert emitted == ["en"]
    assert i18n.current_language() == "en"
    assert page.header.title.text() == "Settings"
    assert page._quick_lang_buttons["en"].property("role") == "primary"
    # 过渡状态结束：控件恢复可用
    assert page.language_combo.isEnabled()
    assert page._quick_lang_buttons["en"].isEnabled()
    assert not page._lang_busy_badge.isVisibleTo(page)

    page._quick_lang_buttons["ja"].click()
    wait_busy_done()
    assert emitted == ["en", "ja"]
    assert page.header.title.text() == "設定"


def test_theme_switch_busy_state(qapp, sandbox):
    pytest.importorskip("PyQt6")
    from PyQt6.QtCore import QEventLoop, QTimer

    from gui.settings_page import SettingsPage

    page = SettingsPage()
    page._theme_buttons["深色"].click()

    # 过渡状态立即可见：主题按钮禁用 + 应用中徽标（文案随当前语言）
    assert not page._theme_buttons["深色"].isEnabled()
    assert page._theme_busy_badge.text() == i18n.tr("settings.theme.applying")

    loop = QEventLoop()
    QTimer.singleShot(page.BUSY_DELAY_MS + 150, loop.quit)
    loop.exec()

    from gui.appearance import current_theme

    assert current_theme() == "深色"
    assert page._theme_buttons["深色"].isEnabled()
    assert not page._theme_busy_badge.isVisibleTo(page)


def test_main_window_retranslates_all_pages(qapp, sandbox, fake_php, monkeypatch):
    pytest.importorskip("PyQt6")
    from PyQt6.QtCore import QEventLoop, QTimer

    import core.nginx_manager as nm

    monkeypatch.setattr(nm.NginxManager, "running", lambda self: False)
    monkeypatch.setattr(nm.NginxManager, "version", lambda self: None)
    monkeypatch.setattr(nm.NginxManager, "installed", lambda self: False)

    from gui.main import MainWindow

    win = MainWindow()
    win.settings_page.set_language("en")

    def wait_busy_done():
        loop = QEventLoop()
        QTimer.singleShot(win.settings_page.BUSY_DELAY_MS + 150, loop.quit)
        loop.exec()

    wait_busy_done()

    visible = [win.tabs.tabText(i) for i in range(win.tabs.count()) if win.tabs.isTabVisible(i)]
    assert visible == ["Home", "Sites", "PHP", "Nginx", "Hosts", "Logs", "Settings"]
    assert win.home_page.header.title.text() == "Dashboard Overview"
    assert win.site_page.header.title.text() == "Sites"
    assert win.ini_page.header.title.text() == "php.ini Configuration"
    assert win.log_page.header.title.text() == "Logs"
    assert win.settings_page.header.title.text() == "Settings"
    assert "Nginx Stopped" in win._sb_nginx.text()
    assert "Switch" in win._sb_php.text()

    # 切回简体中文应完整还原
    win.settings_page.set_language("zh-CN")
    wait_busy_done()
    assert win.home_page.header.title.text() == "控制台概览"
    assert win.site_page.header.title.text() == "站点"
    assert win.log_page.header.title.text() == "日志"
    assert win._sb_nginx.text() == "Nginx 未运行"
