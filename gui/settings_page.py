"""设置页：Bento 卡片布局，整合外观主题、20 种多语言、字体大小、备份迁移、MCP 集成与应用控制。"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core import backup_manager, events, i18n, mcp_http, paths, updater
from core.version import APP_VERSION
from gui import appearance
from gui import tray as tray_prefs
from gui.busy import BusyPageMixin
from gui.ui import (
    PageHeader,
    Switch,
    badge,
    card_panel,
    danger,
    mono_chip,
    primary,
    restyle,
    row_card,
    section_title,
)
from gui.widgets import DownloadBar, DownloadTask


class _CheckUpdateWorker(QThread):
    """在后台线程检查 GitHub Releases 最新版本，避免阻塞界面。"""

    checked = pyqtSignal(object)
    failed = pyqtSignal(str)

    def run(self) -> None:
        try:
            res = updater.check_for_update()
            self.checked.emit(res)
        except Exception as exc:  # noqa: BLE001 — 网络/GitHub API 错误需要传回界面
            self.failed.emit(str(exc))


def _divider() -> QFrame:
    line = QFrame()
    line.setProperty("divider", True)
    line.setFixedHeight(1)
    return line


def _setting_row(
    title: str,
    subtitle: str,
    control: QWidget,
) -> tuple[QFrame, QLabel, QLabel]:
    """卡片内带微底色的左文右控设置行：返回 (行容器, 标题Label, 说明Label) 便于动态翻译。"""
    box = row_card()
    text_col = QVBoxLayout()
    text_col.setContentsMargins(0, 0, 0, 0)
    text_col.setSpacing(2)
    title_lbl = QLabel(title)
    title_lbl.setProperty("role", "strong")
    sub_lbl = QLabel(subtitle)
    sub_lbl.setProperty("role", "muted")
    sub_lbl.setWordWrap(True)
    text_col.addWidget(title_lbl)
    text_col.addWidget(sub_lbl)

    row = QHBoxLayout(box)
    row.setContentsMargins(12, 9, 12, 9)
    row.setSpacing(12)
    row.addLayout(text_col, 1)
    row.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
    return box, title_lbl, sub_lbl


def _card_shell(
    title: str,
    badge_text: str = "",
    badge_kind: str = "gray",
) -> tuple[QFrame, QVBoxLayout, QLabel, QLabel]:
    """统一风格的 Bento 设置卡片壳：标题 + 徽标 + 内容区。"""
    card = card_panel()
    layout = QVBoxLayout(card)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(10)

    head = QHBoxLayout()
    head.setContentsMargins(0, 0, 0, 0)
    head.setSpacing(8)
    title_lbl = QLabel(title, card)
    title_lbl.setObjectName("cardTitle")
    badge_lbl = badge(badge_text, badge_kind)
    badge_lbl.setParent(card)  # 先挂父对象，避免 setVisible(True) 时闪出顶层小窗口
    badge_lbl.setVisible(bool(badge_text))
    head.addWidget(title_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
    head.addWidget(badge_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
    head.addStretch(1)
    layout.addLayout(head)
    return card, layout, title_lbl, badge_lbl


class SettingsPage(BusyPageMixin, QWidget):
    """独立设置页签：外观显示、多语言（20 种常用语言）、数据备份迁移与应用控制。"""

    quit_requested = pyqtSignal()
    imported = pyqtSignal()
    language_changed = pyqtSignal(str)
    # (state, version) -> idle | checking | latest | found | downloading | ready | failed
    update_state_changed = pyqtSignal(str, str)
    # 供主窗口在启动自动检查/自动下载完成后弹窗引导用户
    startup_update_found = pyqtSignal(object)
    startup_update_downloaded = pyqtSignal(object)

    # 过渡状态持续时长（毫秒）：让「应用中…」先画出来，再执行重建样式/全页翻译
    BUSY_DELAY_MS = 30

    def __init__(self) -> None:
        super().__init__()
        self._lang_busy = False
        self._theme_busy = False
        self._update_state = "idle"
        self._update_error = ""
        self._checked_at = ""
        self._latest_release: updater.ReleaseInfo | None = None
        self._check_worker: _CheckUpdateWorker | None = None
        self._auto_dl_task: DownloadTask | None = None
        self._check_from_startup = False
        self._dl_from_startup = False
        self.header = PageHeader(
            i18n.tr("settings.title"),
            i18n.tr("settings.subtitle"),
        )
        self._header_tag = self.header.add_tag(i18n.tr("settings.tag"))

        # --- 左上卡：外观与显示 ---
        appearance_card, app_layout, self._app_card_title, self._app_badge = _card_shell(
            i18n.tr("settings.card.appearance"), "", "blue"
        )
        self._theme_busy_badge = badge(i18n.tr("settings.theme.applying"), "yellow")
        self._theme_busy_badge.setVisible(False)
        app_head = app_layout.itemAt(0).layout()
        app_head.addWidget(self._theme_busy_badge, 0, Qt.AlignmentFlag.AlignVCenter)

        # 过渡定时器挂在页面上：页面销毁时定时器一并销毁，回调不会迟到
        self._pending_theme: str | None = None
        self._pending_lang: str | None = None
        self._theme_timer = QTimer(self)
        self._theme_timer.setSingleShot(True)
        self._theme_timer.timeout.connect(self._finish_theme_switch)
        self._lang_timer = QTimer(self)
        self._lang_timer.setSingleShot(True)
        self._lang_timer.timeout.connect(self._finish_language_switch)

        theme_ctrl = QWidget()
        theme_row = QHBoxLayout(theme_ctrl)
        theme_row.setContentsMargins(0, 0, 0, 0)
        theme_row.setSpacing(6)
        self._theme_buttons: dict[str, QPushButton] = {}
        for name in appearance.THEMES:
            btn = QPushButton(i18n.tr(f"theme.{name}"))
            btn.clicked.connect(lambda _checked=False, n=name: self.set_theme(n))
            theme_row.addWidget(btn)
            self._theme_buttons[name] = btn
        theme_box, self._theme_title, self._theme_desc = _setting_row(
            i18n.tr("settings.theme.title"),
            i18n.tr("settings.theme.desc"),
            theme_ctrl,
        )
        app_layout.addWidget(theme_box)

        font_ctrl = QWidget()
        font_row = QHBoxLayout(font_ctrl)
        font_row.setContentsMargins(0, 0, 0, 0)
        font_row.setSpacing(6)
        self._font_dec_btn = QPushButton("-")
        self._font_dec_btn.setObjectName("fontStepBtn")
        self._font_dec_btn.setToolTip(i18n.tr("settings.font.dec_tip"))
        self._font_dec_btn.clicked.connect(lambda: self._step_font_size(-1))
        self._font_label = QLabel()
        self._font_label.setProperty("monoChip", True)
        self._font_label.setMinimumWidth(52)
        self._font_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._font_inc_btn = QPushButton("+")
        self._font_inc_btn.setObjectName("fontStepBtn")
        self._font_inc_btn.setToolTip(i18n.tr("settings.font.inc_tip"))
        self._font_inc_btn.clicked.connect(lambda: self._step_font_size(1))
        self._font_reset_btn = QPushButton(i18n.tr("settings.font.reset"))
        self._font_reset_btn.clicked.connect(lambda: self.set_font_size(10))
        font_row.addWidget(self._font_dec_btn)
        font_row.addWidget(self._font_label)
        font_row.addWidget(self._font_inc_btn)
        font_row.addWidget(self._font_reset_btn)
        font_box, self._font_title, self._font_desc = _setting_row(
            i18n.tr("settings.font.title"),
            i18n.tr("settings.font.desc"),
            font_ctrl,
        )
        app_layout.addWidget(font_box)

        app_layout.addStretch(1)
        app_layout.addWidget(_divider())
        self._font_preview = QLabel(i18n.tr("settings.font.preview"))
        self._font_preview.setProperty("role", "mono-muted")
        app_layout.addWidget(self._font_preview)

        # --- 右上卡：语言与区域（最常用 20 种语言） ---
        lang_card, lang_layout, self._lang_card_title, self._lang_code_badge = _card_shell(
            i18n.tr("settings.card.language"), "", "blue"
        )
        self._lang_count_badge = badge(i18n.tr("settings.lang.count_badge"), "gray")
        lang_head = lang_layout.itemAt(0).layout()
        lang_head.insertWidget(2, self._lang_count_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        self._lang_busy_badge = badge(i18n.tr("settings.lang.applying"), "yellow")
        self._lang_busy_badge.setVisible(False)
        lang_head.addWidget(self._lang_busy_badge, 0, Qt.AlignmentFlag.AlignVCenter)

        self.language_combo = QComboBox()
        self.language_combo.setMinimumWidth(230)
        self.language_combo.setMaxVisibleItems(12)
        for lang in i18n.LANGUAGES:
            self.language_combo.addItem(lang.display_label, lang.code)
        self.language_combo.currentIndexChanged.connect(self._on_language_combo_changed)

        lang_box, self._lang_title, self._lang_desc = _setting_row(
            i18n.tr("settings.lang.title"),
            i18n.tr("settings.lang.desc"),
            self.language_combo,
        )
        lang_layout.addWidget(lang_box)

        # 常用 5 种语言快捷切换行
        quick_box = row_card()
        quick_layout = QVBoxLayout(quick_box)
        quick_layout.setContentsMargins(12, 9, 12, 9)
        quick_layout.setSpacing(6)
        self._quick_lang_title = section_title(i18n.tr("settings.lang.quick"))
        quick_layout.addWidget(self._quick_lang_title)
        quick_btns_row = QHBoxLayout()
        quick_btns_row.setContentsMargins(0, 0, 0, 0)
        quick_btns_row.setSpacing(6)
        self._quick_lang_buttons: dict[str, QPushButton] = {}
        for code in i18n.QUICK_LANGUAGES:
            lang_obj = i18n.LANGUAGE_MAP[code]
            btn = QPushButton(lang_obj.native_name)
            btn.setToolTip(lang_obj.display_label)
            btn.clicked.connect(lambda _checked=False, c=code: self.set_language(c))
            quick_btns_row.addWidget(btn)
            self._quick_lang_buttons[code] = btn
        quick_btns_row.addStretch(1)
        quick_layout.addLayout(quick_btns_row)
        lang_layout.addWidget(quick_box)

        lang_layout.addStretch(1)
        lang_layout.addWidget(_divider())
        self._lang_footer = QLabel(i18n.tr("settings.lang.footer"))
        self._lang_footer.setProperty("role", "muted")
        lang_layout.addWidget(self._lang_footer)

        # --- 左下卡：数据与备份 ---
        backup_card, backup_layout, self._backup_card_title, _ = _card_shell(
            i18n.tr("settings.card.backup"), "ZIP", "gray"
        )

        backup_ctrl = QWidget()
        backup_row = QHBoxLayout(backup_ctrl)
        backup_row.setContentsMargins(0, 0, 0, 0)
        backup_row.setSpacing(6)
        self.export_btn = QPushButton(i18n.tr("settings.backup.export"))
        self.export_btn.setToolTip(i18n.tr("settings.backup.export_tip"))
        self.export_btn.clicked.connect(self._on_export_clicked)
        self.import_btn = primary(
            i18n.tr("settings.backup.import"),
            i18n.tr("settings.backup.import_tip"),
        )
        self.import_btn.clicked.connect(self.import_config)
        backup_row.addWidget(self.export_btn)
        backup_row.addWidget(self.import_btn)
        backup_box, self._backup_title, self._backup_desc = _setting_row(
            i18n.tr("settings.backup.title"),
            i18n.tr("settings.backup.desc"),
            backup_ctrl,
        )
        backup_layout.addWidget(backup_box)

        self.open_root_btn = QPushButton(i18n.tr("settings.root.open"))
        self.open_root_btn.clicked.connect(self._open_root_dir)
        root_box, self._root_title, self._root_desc = _setting_row(
            i18n.tr("settings.root.title"),
            f"{i18n.tr('settings.root.desc')} · {paths.ROOT}",
            self.open_root_btn,
        )
        backup_layout.addWidget(root_box)
        backup_layout.addStretch(1)

        # --- 右下卡：应用控制 ---
        app_ctrl_card, ctrl_layout, self._ctrl_card_title, _ = _card_shell(
            i18n.tr("settings.card.app"), "LanStack", "gray"
        )

        self._config_chip = mono_chip("config/config.yaml")
        self._config_chip.setToolTip(str(paths.CONFIG_PATH))
        cfg_box, self._cfg_title, self._cfg_desc = _setting_row(
            i18n.tr("settings.config.title"),
            i18n.tr("settings.config.desc"),
            self._config_chip,
        )
        ctrl_layout.addWidget(cfg_box)

        self.tray_switch = Switch()
        self.tray_switch.toggled.connect(self._on_tray_toggled)
        tray_box, self._tray_title, self._tray_desc = _setting_row(
            i18n.tr("settings.tray.title"),
            i18n.tr("settings.tray.desc"),
            self.tray_switch,
        )
        ctrl_layout.addWidget(tray_box)

        self.quit_btn = danger(i18n.tr("settings.quit.btn"))
        self.quit_btn.clicked.connect(lambda _checked=False: self.quit_requested.emit())
        quit_box, self._quit_title, self._quit_desc = _setting_row(
            i18n.tr("settings.quit.title"),
            i18n.tr("settings.quit.desc"),
            self.quit_btn,
        )
        ctrl_layout.addWidget(quit_box)
        ctrl_layout.addStretch(1)

        # --- 版本更新卡（跨两列）：检查更新、自动下载与指定安装目录 ---
        update_card, update_layout, self._update_card_title, self._update_badge = _card_shell(
            i18n.tr("settings.update.title"),
            i18n.tr("settings.update.version_badge", version=APP_VERSION),
            "gray",
        )

        update_ctrl = QWidget()
        update_btn_row = QHBoxLayout(update_ctrl)
        update_btn_row.setContentsMargins(0, 0, 0, 0)
        update_btn_row.setSpacing(6)
        self.check_update_btn = QPushButton(i18n.tr("settings.update.check_btn"))
        self.check_update_btn.clicked.connect(lambda _checked=False: self.check_updates(background=False))
        self.install_update_btn = primary(i18n.tr("settings.update.install_btn"))
        self.install_update_btn.setVisible(False)
        self.install_update_btn.clicked.connect(self.open_update_dialog)
        update_btn_row.addWidget(self.check_update_btn)
        update_btn_row.addWidget(self.install_update_btn)

        update_status_box, self._update_row_title, self._update_status_desc = _setting_row(
            i18n.tr("settings.update.row_title"),
            i18n.tr("settings.update.status_idle", version=APP_VERSION),
            update_ctrl,
        )
        update_layout.addWidget(update_status_box)

        self.startup_check_switch = Switch()
        self.startup_check_switch.toggled.connect(self._on_startup_check_toggled)
        startup_box, self._startup_check_title, self._startup_check_desc = _setting_row(
            i18n.tr("settings.update.startup_title"),
            i18n.tr("settings.update.startup_desc"),
            self.startup_check_switch,
        )
        update_layout.addWidget(startup_box)

        self.auto_download_switch = Switch()
        self.auto_download_switch.toggled.connect(self._on_auto_download_toggled)
        auto_dl_box, self._auto_dl_title, self._auto_dl_desc = _setting_row(
            i18n.tr("settings.update.auto_dl_title"),
            i18n.tr("settings.update.auto_dl_desc"),
            self.auto_download_switch,
        )
        update_layout.addWidget(auto_dl_box)

        dir_ctrl = QWidget()
        dir_btn_row = QHBoxLayout(dir_ctrl)
        dir_btn_row.setContentsMargins(0, 0, 0, 0)
        dir_btn_row.setSpacing(6)
        self.update_dir_browse_btn = QPushButton(i18n.tr("settings.update.dir_browse"))
        self.update_dir_browse_btn.clicked.connect(self._browse_install_dir)
        self.update_dir_reset_btn = QPushButton(i18n.tr("settings.update.dir_reset"))
        self.update_dir_reset_btn.clicked.connect(self._reset_install_dir)
        dir_btn_row.addWidget(self.update_dir_browse_btn)
        dir_btn_row.addWidget(self.update_dir_reset_btn)
        update_dir_box, self._update_dir_title, self._update_dir_desc = _setting_row(
            i18n.tr("settings.update.dir_title"),
            i18n.tr("settings.update.dir_default", path=paths.ROOT),
            dir_ctrl,
        )
        update_layout.addWidget(update_dir_box)

        self._update_download_bar = DownloadBar()
        update_layout.addWidget(self._update_download_bar)

        # --- MCP 集成卡（跨两列）：多客户端配置生成 + 内置 Streamable HTTP 开关 ---
        self._mcp_http_service = mcp_http.McpHttpService()
        mcp_card, mcp_layout, self._mcp_card_title, self._mcp_badge = _card_shell(
            i18n.tr("settings.mcp.title"), "STDIO", "blue"
        )
        self._mcp_desc = QLabel(i18n.tr("settings.mcp.desc"))
        self._mcp_desc.setProperty("role", "muted")
        self._mcp_desc.setWordWrap(True)
        mcp_layout.addWidget(self._mcp_desc)

        # 内置 Streamable HTTP 控制行（供 Dify / n8n / 不支持 stdio 的外部软件直连）
        http_ctrl = QWidget()
        http_row = QHBoxLayout(http_ctrl)
        http_row.setContentsMargins(0, 0, 0, 0)
        http_row.setSpacing(6)
        self._mcp_http_port_lbl = QLabel(i18n.tr("settings.mcp.http_port"))
        self._mcp_http_port_lbl.setProperty("role", "muted")
        self.mcp_http_port = QSpinBox()
        self.mcp_http_port.setRange(1024, 65535)
        self.mcp_http_port.setValue(mcp_http.DEFAULT_HTTP_PORT)
        self.mcp_http_port.valueChanged.connect(self._on_mcp_http_port_changed)
        self.mcp_http_switch = Switch()
        self.mcp_http_switch.toggled.connect(self._on_mcp_http_toggled)
        self._mcp_copy_http_btn = QPushButton(i18n.tr("settings.mcp.copy_http"))
        self._mcp_copy_http_btn.clicked.connect(self._copy_mcp_http_url)
        http_row.addWidget(self._mcp_http_port_lbl)
        http_row.addWidget(self.mcp_http_port)
        http_row.addWidget(self.mcp_http_switch)
        http_row.addWidget(self._mcp_copy_http_btn)
        mcp_http_box, self._mcp_http_title, self._mcp_http_desc = _setting_row(
            i18n.tr("settings.mcp.http_title"),
            i18n.tr("settings.mcp.http_desc"),
            http_ctrl,
        )
        mcp_layout.addWidget(mcp_http_box)

        # 目标软件格式选择行
        client_row = QHBoxLayout()
        client_row.setContentsMargins(0, 0, 0, 0)
        client_row.setSpacing(8)
        self._mcp_client_lbl = QLabel(i18n.tr("settings.mcp.client_label"))
        self._mcp_client_lbl.setProperty("role", "strong")
        self.mcp_client_combo = QComboBox()
        self.mcp_client_combo.setMinimumWidth(280)
        for fmt_key in ("standard", "vscode", "codex", "http"):
            self.mcp_client_combo.addItem(i18n.tr(f"settings.mcp.client.{fmt_key}"), fmt_key)
        self.mcp_client_combo.currentIndexChanged.connect(lambda _i: self._sync_mcp_commands())
        client_row.addWidget(self._mcp_client_lbl)
        client_row.addWidget(self.mcp_client_combo, 1)
        mcp_layout.addLayout(client_row)

        self._mcp_config_edit = QLineEdit()
        self._mcp_config_edit.setReadOnly(True)
        mcp_font = self._mcp_config_edit.font()
        mcp_font.setFamily("Consolas")
        self._mcp_config_edit.setFont(mcp_font)
        mcp_layout.addWidget(self._mcp_config_edit)

        mcp_btns = QHBoxLayout()
        mcp_btns.setContentsMargins(0, 0, 0, 0)
        mcp_btns.setSpacing(8)
        self._mcp_copy_json_btn = primary(i18n.tr("settings.mcp.copy_json"))
        self._mcp_copy_json_btn.clicked.connect(self._copy_mcp_json)
        self._mcp_copy_cli_btn = QPushButton(i18n.tr("settings.mcp.copy_cli"))
        self._mcp_copy_cli_btn.clicked.connect(self._copy_mcp_cli)
        mcp_btns.addWidget(self._mcp_copy_json_btn)
        mcp_btns.addWidget(self._mcp_copy_cli_btn)
        mcp_btns.addStretch(1)
        mcp_layout.addLayout(mcp_btns)

        self._mcp_cli_hint = QLabel()
        self._mcp_cli_hint.setProperty("role", "mono-muted")
        self._mcp_cli_hint.setWordWrap(True)
        self._mcp_cli_hint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        mcp_layout.addWidget(self._mcp_cli_hint)
        self._sync_mcp_http_state()
        self._sync_mcp_commands()

        # --- 2 列 Bento 网格 ---
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(14)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.addWidget(appearance_card, 0, 0)
        grid.addWidget(lang_card, 0, 1)
        grid.addWidget(backup_card, 1, 0)
        grid.addWidget(app_ctrl_card, 1, 1)
        grid.addWidget(update_card, 2, 0, 1, 2)
        grid.addWidget(mcp_card, 3, 0, 1, 2)

        scroll_body = QWidget()
        scroll_body.setAutoFillBackground(False)
        body_layout = QVBoxLayout(scroll_body)
        body_layout.setContentsMargins(0, 0, 4, 4)
        body_layout.setSpacing(14)
        body_layout.addLayout(grid)
        body_layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setObjectName("settingsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea#settingsScroll, QScrollArea#settingsScroll > QWidget > QWidget { background: transparent; }")
        scroll.setWidget(scroll_body)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 14)
        layout.setSpacing(12)
        layout.addWidget(self.header)
        layout.addWidget(scroll, 1)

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

        lang_code = i18n.current_language()
        self._app_badge.setText(f"{i18n.tr(f'theme.{theme}', lang_code)} · {size} pt")
        self._app_badge.setVisible(True)

        self._lang_code_badge.setText(lang_code.upper())
        self._lang_code_badge.setVisible(True)
        idx = self.language_combo.findData(lang_code)
        if idx >= 0 and self.language_combo.currentIndex() != idx:
            self.language_combo.blockSignals(True)
            self.language_combo.setCurrentIndex(idx)
            self.language_combo.blockSignals(False)
        for code, btn in self._quick_lang_buttons.items():
            btn.setProperty("role", "primary" if code == lang_code else "")
            restyle(btn)

        self.tray_switch.blockSignals(True)
        self.tray_switch.setChecked(tray_prefs.minimize_to_tray_enabled())
        self.tray_switch.blockSignals(False)

        upd = updater.load_update_settings()
        self.startup_check_switch.blockSignals(True)
        self.startup_check_switch.setChecked(upd.check_on_startup)
        self.startup_check_switch.blockSignals(False)
        self.auto_download_switch.blockSignals(True)
        self.auto_download_switch.setChecked(upd.auto_download)
        self.auto_download_switch.blockSignals(False)
        self.update_dir_reset_btn.setEnabled(bool(upd.install_dir))
        if (
            self._latest_release is not None
            and self._update_state == "found"
            and updater.cached_download_path(self._latest_release) is not None
        ):
            self._update_state = "ready"

        self.retranslate(lang_code)

    def retranslate(self, lang: str | None = None) -> None:
        """按当前语言刷新本页全部文案（不改变控件对象与状态）。"""
        code = lang or i18n.current_language()
        t = lambda key, **kw: i18n.tr(key, code, **kw)  # noqa: E731

        self.header.title.setText(t("settings.title"))
        self.header.set_subtitle(t("settings.subtitle"))
        self._header_tag.setText(t("settings.tag"))

        self._app_card_title.setText(t("settings.card.appearance"))
        self._theme_busy_badge.setText(t("settings.theme.applying"))
        self._theme_title.setText(t("settings.theme.title"))
        self._theme_desc.setText(t("settings.theme.desc"))
        for name, btn in self._theme_buttons.items():
            btn.setText(t(f"theme.{name}"))
        self._font_title.setText(t("settings.font.title"))
        self._font_desc.setText(t("settings.font.desc"))
        self._font_dec_btn.setToolTip(t("settings.font.dec_tip"))
        self._font_inc_btn.setToolTip(t("settings.font.inc_tip"))
        self._font_reset_btn.setText(t("settings.font.reset"))
        self._font_preview.setText(t("settings.font.preview"))

        self._lang_card_title.setText(t("settings.card.language"))
        self._lang_count_badge.setText(t("settings.lang.count_badge"))
        self._lang_busy_badge.setText(t("settings.lang.applying"))
        self._lang_title.setText(t("settings.lang.title"))
        self._lang_desc.setText(t("settings.lang.desc"))
        self._quick_lang_title.setText(t("settings.lang.quick"))
        self._lang_footer.setText(t("settings.lang.footer"))

        self._backup_card_title.setText(t("settings.card.backup"))
        self._backup_title.setText(t("settings.backup.title"))
        self._backup_desc.setText(t("settings.backup.desc"))
        self.export_btn.setText(t("settings.backup.export"))
        self.export_btn.setToolTip(t("settings.backup.export_tip"))
        self.import_btn.setText(t("settings.backup.import"))
        self.import_btn.setToolTip(t("settings.backup.import_tip"))
        self._root_title.setText(t("settings.root.title"))
        self._root_desc.setText(f"{t('settings.root.desc')} · {paths.ROOT}")
        self.open_root_btn.setText(t("settings.root.open"))

        self._ctrl_card_title.setText(t("settings.card.app"))
        self._cfg_title.setText(t("settings.config.title"))
        self._cfg_desc.setText(t("settings.config.desc"))
        self._tray_title.setText(t("settings.tray.title"))
        self._tray_desc.setText(t("settings.tray.desc"))
        self.tray_switch.retranslate()
        self._quit_title.setText(t("settings.quit.title"))
        self._quit_desc.setText(t("settings.quit.desc"))
        self.quit_btn.setText(t("settings.quit.btn"))

        self._mcp_card_title.setText(t("settings.mcp.title"))
        self._mcp_desc.setText(t("settings.mcp.desc"))
        self._mcp_http_title.setText(t("settings.mcp.http_title"))
        self._mcp_http_desc.setText(t("settings.mcp.http_desc"))
        self._mcp_http_port_lbl.setText(t("settings.mcp.http_port"))
        self.mcp_http_switch.retranslate()
        self._mcp_copy_http_btn.setText(t("settings.mcp.copy_http"))
        self._mcp_client_lbl.setText(t("settings.mcp.client_label"))
        for idx, fmt_key in enumerate(("standard", "vscode", "codex", "http")):
            self.mcp_client_combo.setItemText(idx, t(f"settings.mcp.client.{fmt_key}"))
        self._mcp_copy_json_btn.setText(t("settings.mcp.copy_json"))
        self._mcp_copy_cli_btn.setText(t("settings.mcp.copy_cli"))
        self._mcp_cli_hint.setText(f"{t('settings.mcp.cli_hint')} {self._mcp_cli_command()}")

        self._update_card_title.setText(t("settings.update.title"))
        self._update_row_title.setText(t("settings.update.row_title"))
        self.check_update_btn.setText(t("settings.update.check_btn"))
        self._startup_check_title.setText(t("settings.update.startup_title"))
        self._startup_check_desc.setText(t("settings.update.startup_desc"))
        self.startup_check_switch.retranslate()
        self._auto_dl_title.setText(t("settings.update.auto_dl_title"))
        self._auto_dl_desc.setText(t("settings.update.auto_dl_desc"))
        self.auto_download_switch.retranslate()
        self._update_dir_title.setText(t("settings.update.dir_title"))
        self.update_dir_browse_btn.setText(t("settings.update.dir_browse"))
        self.update_dir_reset_btn.setText(t("settings.update.dir_reset"))
        self._update_download_bar.retranslate()
        self._render_update_status(code)

    def set_theme(self, name: str) -> None:
        """切换主题：先显示过渡状态，再重建全局样式表。"""
        if self._theme_busy or self._lang_busy:
            return
        self._theme_busy = True
        self._pending_theme = name
        self._theme_busy_badge.setVisible(True)
        for btn in self._theme_buttons.values():
            btn.setEnabled(False)
        self._font_dec_btn.setEnabled(False)
        self._font_inc_btn.setEnabled(False)
        self._font_reset_btn.setEnabled(False)
        QApplication.processEvents()
        self._theme_timer.start(self.BUSY_DELAY_MS)

    def _finish_theme_switch(self) -> None:
        name = self._pending_theme
        self._pending_theme = None
        if name is None:
            return
        try:
            appearance.save_appearance(name, appearance.current_font_size())
            appearance.apply_appearance(QApplication.instance())
            self.refresh()
        except RuntimeError:  # noqa: BLE001 — 页面销毁后迟到的回调直接丢弃
            return
        self._theme_busy = False
        self._theme_busy_badge.setVisible(False)
        for btn in self._theme_buttons.values():
            btn.setEnabled(True)
        self._status(i18n.tr("settings.theme.applied", name=i18n.tr(f"theme.{name}")))

    def set_font_size(self, size: int) -> None:
        """字号切换较快，不走过渡状态，直接应用并刷新。"""
        if self._theme_busy or self._lang_busy:
            return
        appearance.save_appearance(appearance.current_theme(), size)
        appearance.apply_appearance(QApplication.instance())
        self.refresh()

    def set_language(self, code: str) -> None:
        """切换语言：先显示过渡状态，再保存配置并广播全页翻译。"""
        if self._lang_busy or self._theme_busy:
            return
        self._lang_busy = True
        self._pending_lang = code
        self.language_combo.setEnabled(False)
        for btn in self._quick_lang_buttons.values():
            btn.setEnabled(False)
        self._lang_busy_badge.setVisible(True)
        QApplication.processEvents()
        self._lang_timer.start(self.BUSY_DELAY_MS)

    def _finish_language_switch(self) -> None:
        code = self._pending_lang
        self._pending_lang = None
        if code is None:
            return
        try:
            saved = i18n.save_language(code)
            lang_name = i18n.LANGUAGE_MAP[saved].native_name
            self.refresh()
            # 广播给主窗口：级联刷新全部页签文案与状态栏
            self.language_changed.emit(saved)
            self.language_combo.setEnabled(True)
            for btn in self._quick_lang_buttons.values():
                btn.setEnabled(True)
            self._lang_busy_badge.setVisible(False)
        except RuntimeError:  # noqa: BLE001 — 页面销毁后迟到的回调直接丢弃
            return
        self._lang_busy = False
        self._status(i18n.tr("settings.lang.applied", name=lang_name))

    def _status(self, text: str, timeout: int = 5000) -> None:
        try:
            self.window().statusBar().showMessage(text, timeout)
        except Exception:  # noqa: BLE001 — 独立使用页面时没有状态栏
            pass

    # ---------- MCP 集成 ----------

    def _mcp_command_args(self) -> tuple[str, list[str]]:
        """MCP 客户端启动本工具的命令：打包 exe 用 --mcp 开关，源码跑脚本。"""
        if getattr(sys, "frozen", False):
            return sys.executable, ["--mcp"]
        script = (paths.ROOT / "core" / "mcp_server.py").resolve()
        return sys.executable, [str(script)]

    def _mcp_http_url(self) -> str:
        if self._mcp_http_service.running:
            return self._mcp_http_service.url
        cfg = mcp_http.load_mcp_settings()
        return f"http://{cfg.host}:{self.mcp_http_port.value()}/mcp"

    def _mcp_client_format(self) -> str:
        return str(self.mcp_client_combo.currentData() or "standard")

    def _mcp_config_json(self, indent: int | None = 2) -> str:
        """兼容既有调用：返回标准 mcpServers JSON（或按客户端格式生成配置）。"""
        command, args = self._mcp_command_args()
        config = {"mcpServers": {"lanstack": {"command": command, "args": args}}}
        return json.dumps(config, ensure_ascii=False, indent=indent)

    def _mcp_client_snippet(self, *, compact: bool = False) -> str:
        """按当前所选目标软件格式生成可直接粘贴的配置片段。"""
        fmt = self._mcp_client_format()
        indent = None if compact else 2
        if fmt == "standard":
            return self._mcp_config_json(indent=indent)
        if fmt == "vscode":
            command, args = self._mcp_command_args()
            payload = {
                "servers": {
                    "lanstack": {
                        "type": "stdio",
                        "command": command,
                        "args": args,
                    }
                }
            }
            return json.dumps(payload, ensure_ascii=False, indent=indent)
        if fmt == "codex":
            command, args = self._mcp_command_args()
            args_toml = ", ".join(json.dumps(a, ensure_ascii=False) for a in args)
            if compact:
                return f'[mcp_servers.lanstack] command = {json.dumps(command, ensure_ascii=False)} args = [{args_toml}]'
            return (
                "[mcp_servers.lanstack]\n"
                f"command = {json.dumps(command, ensure_ascii=False)}\n"
                f"args = [{args_toml}]"
            )
        # fmt == "http"
        url = self._mcp_http_url()
        cfg = mcp_http.load_mcp_settings()
        entry: dict = {"type": "http", "url": url}
        if cfg.token:
            entry["headers"] = {"Authorization": f"Bearer {cfg.token}"}
        payload = {"mcpServers": {"lanstack": entry}}
        return json.dumps(payload, ensure_ascii=False, indent=indent)

    def _mcp_cli_command(self) -> str:
        if self._mcp_client_format() == "http":
            return f"claude mcp add --transport http lanstack {self._mcp_http_url()}"
        command, args = self._mcp_command_args()
        argv = [command, *args]
        joined = subprocess.list2cmdline(argv) if sys.platform == "win32" else shlex.join(argv)
        return f"claude mcp add lanstack -- {joined}"

    def _sync_mcp_http_state(self) -> None:
        cfg = mcp_http.load_mcp_settings()
        self.mcp_http_port.blockSignals(True)
        self.mcp_http_port.setValue(cfg.port)
        self.mcp_http_port.blockSignals(False)
        if cfg.enabled and not self._mcp_http_service.running:
            try:
                self._mcp_http_service.start(cfg.host, cfg.port, token=cfg.token)
            except OSError:
                mcp_http.save_mcp_settings(enabled=False)
                cfg = mcp_http.load_mcp_settings()
        self.mcp_http_switch.blockSignals(True)
        self.mcp_http_switch.setChecked(self._mcp_http_service.running)
        self.mcp_http_switch.blockSignals(False)
        self._refresh_mcp_badge()

    def _refresh_mcp_badge(self) -> None:
        if self._mcp_http_service.running:
            self._mcp_badge.setText(f"STDIO + HTTP :{self._mcp_http_service.bound_port}")
            self._mcp_badge.setProperty("kind", "green")
        else:
            self._mcp_badge.setText("STDIO")
            self._mcp_badge.setProperty("kind", "blue")
        restyle(self._mcp_badge)

    def _on_mcp_http_toggled(self, checked: bool) -> None:
        cfg = mcp_http.load_mcp_settings()
        port = self.mcp_http_port.value()
        if checked:
            try:
                url = self._mcp_http_service.start(cfg.host, port, token=cfg.token)
            except OSError as exc:
                self.mcp_http_switch.blockSignals(True)
                self.mcp_http_switch.setChecked(False)
                self.mcp_http_switch.blockSignals(False)
                self._status(i18n.tr("settings.mcp.http_failed", err=exc))
                self._refresh_mcp_badge()
                return
            mcp_http.save_mcp_settings(enabled=True, port=port)
            events.publish("SUCCESS", "mcp", f"HTTP MCP 已启动：{url}")
            self._status(i18n.tr("settings.mcp.http_started", url=url))
        else:
            self._mcp_http_service.stop()
            mcp_http.save_mcp_settings(enabled=False)
            events.publish("INFO", "mcp", "HTTP MCP 已停止")
            self._status(i18n.tr("settings.mcp.http_stopped"))
        self._refresh_mcp_badge()
        self._sync_mcp_commands()

    def _on_mcp_http_port_changed(self, port: int) -> None:
        cfg = mcp_http.load_mcp_settings()
        mcp_http.save_mcp_settings(port=port)
        if self._mcp_http_service.running:
            try:
                url = self._mcp_http_service.start(cfg.host, port, token=cfg.token)
                self._status(i18n.tr("settings.mcp.http_started", url=url))
            except OSError as exc:
                self._mcp_http_service.stop()
                self.mcp_http_switch.blockSignals(True)
                self.mcp_http_switch.setChecked(False)
                self.mcp_http_switch.blockSignals(False)
                mcp_http.save_mcp_settings(enabled=False)
                self._status(i18n.tr("settings.mcp.http_failed", err=exc))
        self._refresh_mcp_badge()
        self._sync_mcp_commands()

    def _sync_mcp_commands(self) -> None:
        """把当前客户端格式的单行摘要与 CLI 注册命令刷到只读输入框 / 提示行。"""
        self._mcp_config_edit.setText(self._mcp_client_snippet(compact=True))
        self._mcp_cli_hint.setText(f"{i18n.tr('settings.mcp.cli_hint')} {self._mcp_cli_command()}")

    def _copy_mcp_json(self) -> None:
        QApplication.clipboard().setText(self._mcp_client_snippet(compact=False))
        self._status(i18n.tr("settings.mcp.copied"))

    def _copy_mcp_cli(self) -> None:
        QApplication.clipboard().setText(self._mcp_cli_command())
        self._status(i18n.tr("settings.mcp.copied"))

    def _copy_mcp_http_url(self) -> None:
        QApplication.clipboard().setText(self._mcp_http_url())
        self._status(i18n.tr("settings.mcp.copied"))

    def _on_language_combo_changed(self, index: int) -> None:
        code = self.language_combo.itemData(index)
        if code and code != i18n.current_language():
            self.set_language(str(code))

    def _step_font_size(self, delta: int) -> None:
        size = appearance.current_font_size()
        sizes = appearance.FONT_SIZES
        if size in sizes:
            idx = sizes.index(size) + delta
        else:
            idx = min(range(len(sizes)), key=lambda i: abs(sizes[i] - size)) + delta
        idx = max(0, min(len(sizes) - 1, idx))
        self.set_font_size(sizes[idx])

    def _on_export_clicked(self) -> None:
        """导出配置：选路径 + 打包，短任务走按钮内联 loading。"""
        self.busy_sync(
            i18n.tr("busy.backup_export"),
            self.export_config,
            buttons=(self.export_btn,),
            overlay=False,
        )

    def export_config(self) -> None:
        default_name = f"lanstack-backup-{datetime.now().strftime('%Y%m%d-%H%M%S')}.zip"
        path, _ = QFileDialog.getSaveFileName(
            self,
            i18n.tr("dialog.export.title"),
            str(paths.ROOT / default_name),
            i18n.tr("dialog.export.filter"),
        )
        if not path:
            return
        try:
            summary = backup_manager.export_backup(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, i18n.tr("dialog.export.fail"), str(exc))
            return
        QMessageBox.information(
            self,
            i18n.tr("dialog.export.done"),
            i18n.tr(
                "dialog.export.summary",
                path=summary["path"],
                php_count=len(summary["php_versions"]),
                site_count=len(summary["sites"]),
            ),
        )

    def import_config(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            i18n.tr("dialog.import.title"),
            str(paths.ROOT),
            i18n.tr("dialog.export.filter"),
        )
        if not path:
            return
        from gui.import_dialog import ImportDialog

        try:
            dlg = ImportDialog(Path(path), self)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, i18n.tr("dialog.import.fail"), str(exc))
            return
        if dlg.exec() == dlg.DialogCode.Accepted:
            self.imported.emit()

    def _open_root_dir(self) -> None:
        if sys.platform == "win32":
            os.startfile(str(paths.ROOT))  # noqa: S606 — 打开本地已知程序根目录

    # ---------- 版本更新 ----------

    def _render_update_status(self, lang: str | None = None) -> None:
        code = lang or i18n.current_language()
        t = lambda key, **kw: i18n.tr(key, code, **kw)  # noqa: E731
        upd = updater.load_update_settings()
        if upd.install_dir:
            self._update_dir_desc.setText(
                t("settings.update.dir_custom", path=updater.effective_install_dir(upd.install_dir))
            )
        else:
            self._update_dir_desc.setText(t("settings.update.dir_default", path=paths.ROOT))
        self.update_dir_reset_btn.setEnabled(bool(upd.install_dir))

        rel = self._latest_release
        ver = rel.version if rel else APP_VERSION
        state = self._update_state

        if state == "checking":
            badge_text, badge_kind = t("settings.update.version_badge", version=APP_VERSION), "yellow"
            status_text = t("settings.update.status_checking")
            self.install_update_btn.setVisible(False)
        elif state == "latest":
            badge_text, badge_kind = t("settings.update.latest_badge"), "green"
            status_text = t("settings.update.status_latest", version=APP_VERSION, time=self._checked_at)
            self.install_update_btn.setVisible(False)
        elif state == "found" and rel is not None:
            badge_text, badge_kind = t("settings.update.new_badge", version=ver), "blue"
            status_text = t("settings.update.status_found", version=ver, current=APP_VERSION)
            self.install_update_btn.setText(t("settings.update.install_btn"))
            self.install_update_btn.setVisible(True)
        elif state == "downloading" and rel is not None:
            badge_text, badge_kind = t("settings.update.new_badge", version=ver), "yellow"
            status_text = t("settings.update.status_downloading", version=ver)
            self.install_update_btn.setText(t("settings.update.install_btn"))
            self.install_update_btn.setVisible(True)
        elif state == "ready" and rel is not None:
            badge_text, badge_kind = t("settings.update.ready_badge", version=ver), "green"
            status_text = t("settings.update.status_ready", version=ver)
            self.install_update_btn.setText(t("settings.update.install_ready_btn"))
            self.install_update_btn.setVisible(True)
        elif state == "failed":
            badge_text, badge_kind = t("settings.update.version_badge", version=APP_VERSION), "red"
            status_text = t("settings.update.status_failed", error=self._update_error)
            self.install_update_btn.setVisible(rel is not None)
        else:
            badge_text, badge_kind = t("settings.update.version_badge", version=APP_VERSION), "gray"
            status_text = t("settings.update.status_idle", version=APP_VERSION)
            self.install_update_btn.setVisible(False)

        self._update_badge.setText(badge_text)
        self._update_badge.setProperty("kind", badge_kind)
        restyle(self._update_badge)
        self._update_status_desc.setText(status_text)

    def _on_startup_check_toggled(self, checked: bool) -> None:
        updater.save_update_settings(check_on_startup=checked)
        self._status(i18n.tr("settings.update.saved"))

    def _on_tray_toggled(self, checked: bool) -> None:
        tray_prefs.save_minimize_to_tray(checked)
        self._status(i18n.tr("common.saved"))

    def _on_auto_download_toggled(self, checked: bool) -> None:
        updater.save_update_settings(auto_download=checked)
        self._status(i18n.tr("settings.update.saved"))

    def _browse_install_dir(self) -> None:
        current_dir = str(updater.effective_install_dir())
        chosen = QFileDialog.getExistingDirectory(
            self,
            i18n.tr("settings.update.dir_dialog"),
            current_dir,
        )
        if not chosen:
            return
        try:
            is_default = Path(chosen).resolve() == paths.ROOT.resolve()
        except OSError:
            is_default = chosen == str(paths.ROOT)
        updater.save_update_settings(install_dir="" if is_default else chosen)
        self._render_update_status()
        self._status(i18n.tr("settings.update.saved"))

    def _reset_install_dir(self) -> None:
        updater.save_update_settings(install_dir="")
        self._render_update_status()
        self._status(i18n.tr("settings.update.saved"))

    def check_updates(self, *, background: bool = False) -> None:
        if self._check_worker is not None and self._check_worker.isRunning():
            return
        self._check_from_startup = background
        self._update_state = "checking"
        self._update_error = ""
        self.check_update_btn.setEnabled(False)
        self._render_update_status()
        self.update_state_changed.emit("checking", APP_VERSION)

        worker = _CheckUpdateWorker()
        self._check_worker = worker
        worker.checked.connect(self._on_check_finished)
        worker.failed.connect(self._on_check_failed)
        worker.finished.connect(lambda w=worker: self._release_check_worker(w))
        worker.start()

    def _release_check_worker(self, worker: _CheckUpdateWorker) -> None:
        if self._check_worker is worker:
            self._check_worker = None
        worker.deleteLater()

    def _on_check_finished(self, result: updater.UpdateCheckResult) -> None:
        self._check_worker = None
        self.check_update_btn.setEnabled(True)
        settings = updater.load_update_settings()

        if result.has_update and result.release is not None:
            rel = result.release
            self._latest_release = rel
            events.publish("INFO", "updater", f"发现新版本 v{rel.version}")
            cached = updater.cached_download_path(rel)
            if cached is not None:
                self._update_state = "ready"
                self._render_update_status()
                self.update_state_changed.emit("ready", rel.version)
                if self._check_from_startup:
                    if rel.version != settings.skipped_version:
                        self.startup_update_downloaded.emit(rel)
                else:
                    self.open_update_dialog()
                return

            if settings.auto_download and rel.asset_url:
                self.start_auto_download(rel, from_startup=self._check_from_startup)
                return

            self._update_state = "found"
            self._render_update_status()
            self.update_state_changed.emit("found", rel.version)
            if self._check_from_startup:
                if rel.version != settings.skipped_version:
                    self.startup_update_found.emit(rel)
            else:
                self.open_update_dialog()
            return

        self._latest_release = None
        self._checked_at = result.checked_at
        self._update_state = "latest"
        self._render_update_status()
        self.update_state_changed.emit("latest", APP_VERSION)
        if not self._check_from_startup:
            self._status(
                i18n.tr("settings.update.status_latest", version=APP_VERSION, time=result.checked_at)
            )

    def _on_check_failed(self, err: str) -> None:
        self._check_worker = None
        self.check_update_btn.setEnabled(True)
        self._update_state = "failed"
        self._update_error = err
        self._render_update_status()
        self.update_state_changed.emit("failed", APP_VERSION)
        events.publish("WARN", "updater", f"检查更新失败：{err}")

    def start_auto_download(
        self,
        release: updater.ReleaseInfo,
        *,
        from_startup: bool = False,
    ) -> None:
        if self._auto_dl_task is not None and self._auto_dl_task.isRunning():
            return
        self._latest_release = release
        self._dl_from_startup = from_startup
        self._update_state = "downloading"
        self._update_error = ""
        self._render_update_status()
        self.update_state_changed.emit("downloading", release.version)

        task = DownloadTask(
            lambda progress=None, cancel=None: str(
                updater.download_update(release, progress=progress, cancel=cancel)
            ),
            parent=self,
        )
        self._auto_dl_task = task
        task.done.connect(self._on_auto_download_done)
        task.failed.connect(self._on_auto_download_failed)
        self._update_download_bar.start(task)

    def _on_auto_download_done(self, _path: str) -> None:
        self._auto_dl_task = None
        rel = self._latest_release
        if rel is None:
            return
        self._update_state = "ready"
        self._render_update_status()
        self.update_state_changed.emit("ready", rel.version)
        events.publish("SUCCESS", "updater", f"新版本 v{rel.version} 已自动下载完成")
        if self._dl_from_startup:
            if rel.version != updater.load_update_settings().skipped_version:
                self.startup_update_downloaded.emit(rel)
        else:
            self.open_update_dialog()

    def _on_auto_download_failed(self, err: str) -> None:
        task = self._auto_dl_task
        cancelled = task is not None and task.is_cancelled()
        self._auto_dl_task = None
        if cancelled and self._latest_release is not None:
            self._update_download_bar.reset(i18n.tr("common.cancelled"))
            self._update_state = "found"
            self._update_error = ""
            self._render_update_status()
            self.update_state_changed.emit("found", self._latest_release.version)
            return
        self._update_download_bar.reset(i18n.tr("common.failed"))
        self._update_state = "failed"
        self._update_error = err
        self._render_update_status()
        self.update_state_changed.emit("failed", APP_VERSION)
        events.publish("WARN", "updater", f"自动下载更新失败：{err}")

    def open_update_dialog(self, *, launch_detached: bool = True) -> None:
        rel = self._latest_release
        if rel is None:
            self.check_updates(background=False)
            return
        from gui.update_dialog import UpdateDialog

        dlg = UpdateDialog(rel, self, launch_detached=launch_detached)
        dlg.exec()
        self.refresh()
        if dlg.needs_app_quit:
            self.quit_requested.emit()

    def shutdown_workers(self) -> None:
        """主窗口关闭时安全停止后台更新检查、下载线程与内置 HTTP MCP 服务。"""
        self._mcp_http_service.stop()
        if self._check_worker is not None and self._check_worker.isRunning():
            try:
                self._check_worker.checked.disconnect(self._on_check_finished)
                self._check_worker.failed.disconnect(self._on_check_failed)
            except (TypeError, RuntimeError):
                pass
            self._check_worker.wait(2000)
        if self._auto_dl_task is not None and self._auto_dl_task.isRunning():
            self._auto_dl_task.cancel()
            self._auto_dl_task.wait(2000)
