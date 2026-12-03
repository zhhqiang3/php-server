"""设置页：外观主题、字体大小、程序目录与退出控制。"""

from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core import backup_manager, paths
from gui import appearance
from gui.ui import PageHeader, card_panel, danger, primary, restyle


def _divider() -> QFrame:
    line = QFrame()
    line.setProperty("divider", "true")
    line.setFixedHeight(1)
    return line


def _setting_row(title: str, subtitle: str, control: QWidget) -> QHBoxLayout:
    """左文右控的设置行：标题 + 灰色说明文字在左，操作控件在右。"""
    text_col = QVBoxLayout()
    text_col.setContentsMargins(0, 0, 0, 0)
    text_col.setSpacing(2)
    title_lbl = QLabel(title)
    title_lbl.setStyleSheet("font-weight: 600; background: transparent; border: none;")
    sub_lbl = QLabel(subtitle)
    sub_lbl.setStyleSheet("color: #8b8b8b; background: transparent; border: none;")
    text_col.addWidget(title_lbl)
    text_col.addWidget(sub_lbl)

    row = QHBoxLayout()
    row.setSpacing(12)
    row.addLayout(text_col, 1)
    row.addWidget(control)
    return row


class SettingsPage(QWidget):
    """独立设置页签：整合原顶部「文件 / 设置」菜单功能及配置导出导入。"""

    quit_requested = pyqtSignal()
    imported = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self.header = PageHeader("设置", "外观主题、字体大小与应用控制")

        # --- 外观卡片 ---
        appearance_card = card_panel()
        app_layout = QVBoxLayout(appearance_card)
        app_layout.setContentsMargins(16, 14, 16, 14)
        app_layout.setSpacing(12)

        app_title = QLabel("外观")
        app_title.setObjectName("cardTitle")
        app_layout.addWidget(app_title)

        theme_ctrl = QWidget()
        theme_row = QHBoxLayout(theme_ctrl)
        theme_row.setContentsMargins(0, 0, 0, 0)
        theme_row.setSpacing(6)
        self._theme_buttons: dict[str, QPushButton] = {}
        for name in appearance.THEMES:
            btn = QPushButton(name)
            btn.clicked.connect(lambda _checked=False, n=name: self.set_theme(n))
            theme_row.addWidget(btn)
            self._theme_buttons[name] = btn
        app_layout.addLayout(_setting_row("主题", "选择浅色、深色或跟随系统自动切换", theme_ctrl))

        app_layout.addWidget(_divider())

        font_ctrl = QWidget()
        font_row = QHBoxLayout(font_ctrl)
        font_row.setContentsMargins(0, 0, 0, 0)
        font_row.setSpacing(6)
        self._font_dec_btn = QPushButton("-")
        self._font_dec_btn.setObjectName("fontStepBtn")
        self._font_dec_btn.setToolTip("减小字体")
        self._font_dec_btn.clicked.connect(lambda: self._step_font_size(-1))
        self._font_label = QLabel()
        self._font_label.setMinimumWidth(48)
        self._font_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._font_inc_btn = QPushButton("+")
        self._font_inc_btn.setObjectName("fontStepBtn")
        self._font_inc_btn.setToolTip("增大字体")
        self._font_inc_btn.clicked.connect(lambda: self._step_font_size(1))
        self._font_reset_btn = QPushButton("恢复默认")
        self._font_reset_btn.clicked.connect(lambda: self.set_font_size(10))
        font_row.addWidget(self._font_dec_btn)
        font_row.addWidget(self._font_label)
        font_row.addWidget(self._font_inc_btn)
        font_row.addWidget(self._font_reset_btn)
        app_layout.addLayout(_setting_row("字体大小", "调整全局界面字号（9–18 pt）", font_ctrl))

        # --- 应用与文件卡片 ---
        system_card = card_panel()
        sys_layout = QVBoxLayout(system_card)
        sys_layout.setContentsMargins(16, 14, 16, 14)
        sys_layout.setSpacing(12)

        sys_title = QLabel("应用与文件")
        sys_title.setObjectName("cardTitle")
        sys_layout.addWidget(sys_title)

        backup_ctrl = QWidget()
        backup_row = QHBoxLayout(backup_ctrl)
        backup_row.setContentsMargins(0, 0, 0, 0)
        backup_row.setSpacing(6)
        self.export_btn = QPushButton("导出")
        self.export_btn.setToolTip("导出当前配置、站点与各版本 php.ini（不含网站目录和二进制文件）")
        self.export_btn.clicked.connect(self.export_config)
        self.import_btn = primary("导入", "导入配置包，并自动下载缺失的 PHP / Nginx 版本")
        self.import_btn.clicked.connect(self.import_config)
        backup_row.addWidget(self.export_btn)
        backup_row.addWidget(self.import_btn)
        sys_layout.addLayout(
            _setting_row(
                "配置备份与迁移",
                "导出/导入配置、站点与 php.ini；导入时自动下载缺失版本",
                backup_ctrl,
            )
        )

        sys_layout.addWidget(_divider())

        self.open_root_btn = QPushButton("打开目录")
        self.open_root_btn.clicked.connect(self._open_root_dir)
        sys_layout.addLayout(
            _setting_row("工作目录", f"配置文件与数据位于 {paths.ROOT}", self.open_root_btn)
        )

        sys_layout.addWidget(_divider())

        self.quit_btn = danger("退出")
        self.quit_btn.clicked.connect(lambda _checked=False: self.quit_requested.emit())
        sys_layout.addLayout(_setting_row("退出应用", "关闭岚栈 LanStack 主窗口", self.quit_btn))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        layout.addWidget(self.header)
        layout.addWidget(appearance_card)
        layout.addWidget(system_card)
        layout.addStretch(1)

        self.refresh()

    def refresh(self) -> None:
        theme = appearance.current_theme()
        for name, btn in self._theme_buttons.items():
            btn.setProperty("role", "primary" if name == theme else "")
            restyle(btn)
        size = appearance.current_font_size()
        self._font_label.setText(f"{size} pt")
        self._font_dec_btn.setEnabled(size > appearance.FONT_SIZES[0])
        self._font_inc_btn.setEnabled(size < appearance.FONT_SIZES[-1])
        self._font_reset_btn.setEnabled(size != 10)

    def set_theme(self, name: str) -> None:
        appearance.save_appearance(name, appearance.current_font_size())
        appearance.apply_appearance(QApplication.instance())
        self.refresh()

    def set_font_size(self, size: int) -> None:
        appearance.save_appearance(appearance.current_theme(), size)
        appearance.apply_appearance(QApplication.instance())
        self.refresh()

    def _step_font_size(self, delta: int) -> None:
        size = appearance.current_font_size()
        sizes = appearance.FONT_SIZES
        if size in sizes:
            idx = sizes.index(size) + delta
        else:
            idx = min(range(len(sizes)), key=lambda i: abs(sizes[i] - size)) + delta
        idx = max(0, min(len(sizes) - 1, idx))
        self.set_font_size(sizes[idx])

    def export_config(self) -> None:
        default_name = f"lanstack-backup-{datetime.now().strftime('%Y%m%d-%H%M%S')}.zip"
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出配置",
            str(paths.ROOT / default_name),
            "配置压缩包 (*.zip)",
        )
        if not path:
            return
        try:
            summary = backup_manager.export_backup(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "导出失败", str(exc))
            return
        QMessageBox.information(
            self,
            "导出完成",
            f"已导出到：{summary['path']}\n"
            f"PHP 版本：{len(summary['php_versions'])} 个 · 站点：{len(summary['sites'])} 个",
        )

    def import_config(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "导入配置",
            str(paths.ROOT),
            "配置压缩包 (*.zip)",
        )
        if not path:
            return
        from gui.import_dialog import ImportDialog

        try:
            dlg = ImportDialog(Path(path), self)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "无法读取配置包", str(exc))
            return
        if dlg.exec() == dlg.DialogCode.Accepted:
            self.imported.emit()

    def _open_root_dir(self) -> None:
        if sys.platform == "win32":
            os.startfile(str(paths.ROOT))  # noqa: S606 — 打开本地已知程序根目录
