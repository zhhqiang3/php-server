"""外观设置：主题（明/暗/跟随系统）与字体大小，持久化到 config.yaml。"""

from __future__ import annotations

from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication

from core.paths import load_config, save_config

THEMES = ("跟随系统", "深色", "浅色")
FONT_SIZES = (9, 10, 11, 12, 13, 14, 16, 18)


def current_theme() -> str:
    return str(load_config().get("ui", {}).get("theme", "跟随系统"))


def current_font_size() -> int:
    return int(load_config().get("ui", {}).get("font_size", 10))


def save_appearance(theme: str, font_size: int) -> None:
    cfg = load_config()
    cfg.setdefault("ui", {})["theme"] = theme
    cfg["ui"]["font_size"] = int(font_size)
    save_config(cfg)


def is_dark(app: QApplication) -> bool:
    """当前用的是不是深色底。"""
    if current_theme() == "深色":
        return True
    if current_theme() == "浅色":
        return False
    from PyQt6.QtCore import Qt

    return app.styleHints().colorScheme() == Qt.ColorScheme.Dark


def apply_appearance(app: QApplication, theme: str = None, font_size: int = None) -> None:
    """设置全局字体与调色板。参数缺省时从配置读取。"""
    cfg = load_config().get("ui", {})
    theme = theme or cfg.get("theme", "跟随系统")
    font_size = int(font_size or cfg.get("font_size", 10))

    font = app.font()
    font.setPointSize(font_size)
    app.setFont(font)

    app.setStyle("Fusion")
    if theme == "浅色":
        palette = _light_palette()
        dark = False
    elif theme == "深色":
        palette = _dark_palette()
        dark = True
    else:
        # 跟随系统：由 Qt 判断深浅
        from PyQt6.QtCore import Qt

        dark = app.styleHints().colorScheme() == Qt.ColorScheme.Dark
        palette = _dark_palette() if dark else _light_palette()
    app.setPalette(palette)

    from gui.ui import build_stylesheet, header_style

    app.setStyleSheet(build_stylesheet(dark) + header_style(dark))


def _dark_palette() -> QPalette:
    """深色 token（与 Stitch 设计稿一致）：窗口 #1e1e1e、输入 #252525、卡片 #2b2b2b。"""
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(30, 30, 30))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(240, 240, 240))
    palette.setColor(QPalette.ColorRole.Base, QColor(37, 37, 37))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(43, 43, 43))
    palette.setColor(QPalette.ColorRole.Text, QColor(240, 240, 240))
    palette.setColor(QPalette.ColorRole.Button, QColor(43, 43, 43))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(240, 240, 240))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(43, 43, 43))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(240, 240, 240))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(63, 146, 217))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(255, 255, 255))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(139, 139, 139))
    palette.setColor(QPalette.ColorRole.Link, QColor(79, 159, 226))
    return palette


def _light_palette() -> QPalette:
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(242, 243, 245))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(28, 28, 28))
    palette.setColor(QPalette.ColorRole.Base, QColor(255, 255, 255))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(250, 250, 250))
    palette.setColor(QPalette.ColorRole.Text, QColor(28, 28, 28))
    palette.setColor(QPalette.ColorRole.Button, QColor(235, 236, 238))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(28, 28, 28))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(250, 250, 250))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(28, 28, 28))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(47, 111, 181))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(255, 255, 255))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(122, 122, 122))
    palette.setColor(QPalette.ColorRole.Link, QColor(58, 127, 199))
    return palette
