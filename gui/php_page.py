"""PHP 页：已装版本队列、下载安装、扩展编辑与 FastCGI 重启。

对齐 Stitch 导出的 php_php_nginx 稿：版本表带「架构 / SAPI」「安装目录及监听端口」
和行内操作，下半区是带 Switch 的扩展卡片列表 + 运行时模块，底部「丢弃更改 /
保存修改并重启 FastCGI」形成编辑闭环。稿面里的 LATEST、扩展版本号等示意值用
真实数据（版本排序、dll 文件名、php -m）代替，不写死假版本号。
"""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QIntValidator, QPalette
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core import events, i18n
from core.cgi_manager import CgiManager
from core.ini_editor import EXTENSIONS, IniEditor
from core.php_manager import PHPManager, _version_key
from core.version_pruner import build_plan, prune
from gui.busy import BusyPageMixin
from gui.ui import (
    PageHeader,
    Switch,
    badge,
    card_panel,
    danger,
    ghost,
    mono_chip,
    primary,
    section_title,
)
from gui.widgets import DownloadBar, DownloadTask


class PhpPage(BusyPageMixin, QWidget):
    changed = pyqtSignal()
    view_ini_requested = pyqtSignal(str)  # 请求打开某个版本的 php.ini 配置
    port_changed = pyqtSignal(str, int)  # (版本, 新端口)：通知其它页面刷新 upstream 展示

    def __init__(self) -> None:
        super().__init__()
        self.mgr = PHPManager()
        self.editor = IniEditor()
        self._modules_cache: dict[str, list[str]] = {}
        self._ext_states: dict[str, bool] = {}
        self._ext_dirty: set[str] = set()
        self._ext_filter = ""
        # QTableWidget 不会自动销毁旧的 cellWidget，自己登记以便刷新时显式清理
        self._list_widgets: list[tuple[int, int, QWidget]] = []
        self._ext_widgets: list[tuple[int, int, QWidget]] = []

        # --- 已安装版本表（稿面：版本号 / 状态 / 架构·SAPI / 目录及端口 / 操作）---
        self.list = QTableWidget(0, 6)
        self.list.setHorizontalHeaderLabels(
            [
                i18n.tr("php.col.version"),
                i18n.tr("php.col.status"),
                i18n.tr("php.col.arch"),
                i18n.tr("php.col.dir_port"),
                i18n.tr("php.col.ini"),
                i18n.tr("php.col.actions"),
            ]
        )
        self.list.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.list.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.list.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.list.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.list.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.list.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.list.setColumnWidth(5, 112)
        self.list.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.list.setShowGrid(False)
        self.list.verticalHeader().setVisible(False)
        self.list.verticalHeader().setDefaultSectionSize(32)
        self.list.currentCellChanged.connect(lambda *_: self._load_detail())
        # 单击「版本号」列即可切换当前版本（表格项着色成链接，避免 setCellWidget 叠字）
        self.list.cellClicked.connect(self._on_version_cell_clicked)
        # 双击行 -> 打开该版本的 php.ini（doubleClicked 带 QModelIndex，要忽略）
        self.list.doubleClicked.connect(lambda _index: self.view_ini())

        self.active = QLabel(i18n.tr("php.active_fmt", version=i18n.tr("common.unselected")))
        self.active.setStyleSheet("background: transparent; border: none;")

        self._use_btn = QPushButton(i18n.tr("php.set_active"))
        self._use_btn.setToolTip(i18n.tr("php.set_active_tip"))
        self._use_btn.clicked.connect(self._on_use_clicked)
        self._ini_btn = primary(i18n.tr("php.edit_ini"), i18n.tr("php.edit_ini_tip"))
        self._ini_btn.clicked.connect(self.view_ini)
        self.remove_btn = danger(i18n.tr("common.delete"))
        self.remove_btn.setToolTip(i18n.tr("php.delete_tip"))
        self.remove_btn.clicked.connect(self._on_remove_clicked)
        # --- 版本操作 + 下载安装合并成一条紧凑控制条，给版本表留出高度 ---
        self.major = QComboBox()
        self._install_btn = QPushButton(i18n.tr("php.install_latest"))
        self._install_btn.setToolTip(i18n.tr("php.install_latest_tip"))
        self._install_btn.clicked.connect(self.install_latest)
        self.prune_btn = QPushButton(i18n.tr("php.prune"))
        self.prune_btn.setToolTip(i18n.tr("php.prune_tip"))
        self.prune_btn.clicked.connect(self._on_prune_clicked)
        self.download = DownloadBar()
        self._major_lbl = QLabel(i18n.tr("php.major"))
        controls = QHBoxLayout()
        controls.setContentsMargins(10, 8, 10, 8)
        controls.setSpacing(8)
        controls.addWidget(self.remove_btn)
        controls.addWidget(self._use_btn)
        controls.addWidget(self._ini_btn)
        controls.addWidget(self._major_lbl)
        controls.addWidget(self.major)
        controls.addWidget(self._install_btn)
        controls.addWidget(self.prune_btn)
        controls.addStretch(1)

        version_card = card_panel()
        version_layout = QVBoxLayout(version_card)
        version_layout.setContentsMargins(0, 0, 0, 0)
        version_layout.setSpacing(0)
        info_row = QHBoxLayout()
        info_row.setContentsMargins(10, 8, 10, 4)
        info_row.setSpacing(8)
        self._installed_sec_lbl = section_title(i18n.tr("php.installed_section"))
        info_row.addWidget(self._installed_sec_lbl)
        info_row.addWidget(self.active)
        info_row.addStretch(1)
        # FastCGI 端口编辑：改端口时同步 config.yaml、站点片段与 Nginx / php-cgi
        self._port_lbl = QLabel(i18n.tr("php.port_label"))
        self.port_edit = QLineEdit()
        self.port_edit.setFixedWidth(72)
        self.port_edit.setValidator(QIntValidator(1024, 65535, self))
        self.port_edit.setToolTip(i18n.tr("php.port_tip"))
        self._port_apply_btn = QPushButton(i18n.tr("php.port_apply"))
        self._port_apply_btn.setToolTip(i18n.tr("php.port_apply_tip"))
        self._port_apply_btn.clicked.connect(lambda _checked=False: self._on_change_port_clicked())
        self._port_auto_btn = ghost(i18n.tr("php.port_auto"))
        self._port_auto_btn.setToolTip(i18n.tr("php.port_auto_tip"))
        self._port_auto_btn.clicked.connect(
            lambda _checked=False: self._on_change_port_clicked(None)
        )
        for w in (self._port_lbl, self.port_edit, self._port_apply_btn, self._port_auto_btn):
            info_row.addWidget(w)
        version_layout.addLayout(info_row)
        self.list.setMinimumHeight(100)
        version_layout.addWidget(self.list, 1)
        version_layout.addLayout(controls)
        version_layout.addWidget(self.download)
        self._version_hint = QLabel(i18n.tr("php.version_hint"))
        self._version_hint.setWordWrap(True)
        self._version_hint.setStyleSheet(
            "color: #8b8b8b; background: transparent; border: none; padding: 0 10px 8px;"
        )
        version_layout.addWidget(self._version_hint)

        # --- 依赖与扩展（稿面：卡片式扩展列表 + 运行时模块）---
        self.detail_title = QLabel(i18n.tr("php.detail_empty"))
        self.detail_title.setStyleSheet("font-weight: 600; background: transparent; border: none;")

        self.ext_filter_edit = QLineEdit()
        self.ext_filter_edit.setPlaceholderText(i18n.tr("php.ext_filter"))
        self.ext_filter_edit.setClearButtonEnabled(True)
        self.ext_filter_edit.textChanged.connect(self._on_filter_changed)

        self.ext_table = QTableWidget(0, 4)
        self.ext_table.setHorizontalHeaderLabels(
            [
                i18n.tr("php.ext_col.name"),
                i18n.tr("php.ext_col.status"),
                i18n.tr("php.ext_col.note"),
                i18n.tr("php.ext_col.switch"),
            ]
        )
        self.ext_table.verticalHeader().setVisible(False)
        self.ext_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.ext_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.ext_table.setShowGrid(False)
        self.ext_table.verticalHeader().setDefaultSectionSize(30)
        self.ext_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.ext_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self.ext_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.ext_table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.ResizeMode.ResizeToContents
        )

        self.modules = QComboBox()
        self.modules_info = QLabel(i18n.tr("php.modules_empty"))
        self.modules_info.setWordWrap(True)
        self.modules_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._mods_lbl = QLabel(i18n.tr("php.modules_label"))
        mods_row = QHBoxLayout()
        mods_row.setContentsMargins(12, 0, 12, 12)
        mods_row.setSpacing(8)
        mods_row.addWidget(self._mods_lbl)
        mods_row.addWidget(self.modules, 1)
        mods_row.addWidget(self.modules_info, 3)

        ext_tab = QWidget()
        ext_layout = QVBoxLayout(ext_tab)
        ext_layout.setContentsMargins(0, 8, 0, 0)
        ext_layout.setSpacing(8)
        ext_layout.addWidget(self.ext_table, 1)

        mods_tab = QWidget()
        mods_layout = QVBoxLayout(mods_tab)
        mods_layout.setContentsMargins(0, 8, 0, 0)
        mods_layout.setSpacing(10)
        mods_layout.addLayout(mods_row)
        mods_layout.addStretch(1)

        self._deps_tabs = QTabWidget()
        self._deps_tabs.addTab(ext_tab, i18n.tr("php.tab.ext"))
        self._deps_tabs.addTab(mods_tab, i18n.tr("php.tab.mods"))

        self._refresh_ext_btn = QPushButton(i18n.tr("common.reload"))
        self._refresh_ext_btn.setToolTip(i18n.tr("php.reload_ext_tip"))
        self._refresh_ext_btn.clicked.connect(self.discard_changes)
        self._discard_btn = QPushButton(i18n.tr("php.discard"))
        self._discard_btn.setToolTip(i18n.tr("php.discard_tip"))
        self._discard_btn.clicked.connect(self.discard_changes)
        self.save_ext_btn = primary(i18n.tr("php.save_restart"))
        self.save_ext_btn.setToolTip(i18n.tr("php.save_restart_tip"))
        self.save_ext_btn.clicked.connect(self._on_save_extensions_clicked)

        deps_card = card_panel()
        deps_layout = QVBoxLayout(deps_card)
        deps_layout.setContentsMargins(12, 12, 12, 10)
        deps_layout.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(self.detail_title)
        head.addStretch(1)
        head.addWidget(self.ext_filter_edit, 1)
        head.addWidget(self._refresh_ext_btn)
        deps_layout.addLayout(head)
        deps_layout.addWidget(self._deps_tabs, 1)
        self._deps_hint = QLabel(i18n.tr("php.deps_hint"))
        self._deps_hint.setStyleSheet("color: #8b8b8b; background: transparent; border: none;")
        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addWidget(self._deps_hint)
        footer.addStretch(1)
        footer.addWidget(self._discard_btn)
        footer.addWidget(self.save_ext_btn)
        deps_layout.addLayout(footer)

        # --- 标题栏 ---
        self.header = PageHeader(i18n.tr("php.title"), i18n.tr("php.subtitle"))
        self.header.add_tag("CLI / FastCGI")
        self._all_btn = QPushButton(i18n.tr("php.all_versions"))
        self._all_btn.setToolTip(i18n.tr("php.all_versions_tip"))
        self._all_btn.clicked.connect(self.browse_available)
        self._header_add_btn = primary(i18n.tr("php.install_latest"))
        self._header_add_btn.setToolTip(i18n.tr("php.install_latest_tip"))
        self._header_add_btn.clicked.connect(self.install_latest)
        self.header.add_actions([self._all_btn, self._header_add_btn])

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        layout.addWidget(self.header)
        layout.addWidget(version_card, 2)
        layout.addWidget(deps_card, 3)

        self.refresh()

    def retranslate(self) -> None:
        self.header.title.setText(i18n.tr("php.title"))
        self.header.set_subtitle(i18n.tr("php.subtitle"))
        self._all_btn.setText(i18n.tr("php.all_versions"))
        self._all_btn.setToolTip(i18n.tr("php.all_versions_tip"))
        self._header_add_btn.setText(i18n.tr("php.install_latest"))
        self._header_add_btn.setToolTip(i18n.tr("php.install_latest_tip"))
        self.list.setHorizontalHeaderLabels(
            [
                i18n.tr("php.col.version"),
                i18n.tr("php.col.status"),
                i18n.tr("php.col.arch"),
                i18n.tr("php.col.dir_port"),
                i18n.tr("php.col.ini"),
                i18n.tr("php.col.actions"),
            ]
        )
        self._port_lbl.setText(i18n.tr("php.port_label"))
        self.port_edit.setToolTip(i18n.tr("php.port_tip"))
        self._port_apply_btn.setText(i18n.tr("php.port_apply"))
        self._port_apply_btn.setToolTip(i18n.tr("php.port_apply_tip"))
        self._port_auto_btn.setText(i18n.tr("php.port_auto"))
        self._port_auto_btn.setToolTip(i18n.tr("php.port_auto_tip"))
        self._use_btn.setText(i18n.tr("php.set_active"))
        self._use_btn.setToolTip(i18n.tr("php.set_active_tip"))
        self._ini_btn.setText(i18n.tr("php.edit_ini"))
        self._ini_btn.setToolTip(i18n.tr("php.edit_ini_tip"))
        self.remove_btn.setText(i18n.tr("common.delete"))
        self.remove_btn.setToolTip(i18n.tr("php.delete_tip"))
        self._major_lbl.setText(i18n.tr("php.major"))
        self._install_btn.setText(i18n.tr("php.install_latest"))
        self._install_btn.setToolTip(i18n.tr("php.install_latest_tip"))
        self.prune_btn.setText(i18n.tr("php.prune"))
        self.prune_btn.setToolTip(i18n.tr("php.prune_tip"))
        self._installed_sec_lbl.setText(i18n.tr("php.installed_section"))
        self._version_hint.setText(i18n.tr("php.version_hint"))
        self.ext_filter_edit.setPlaceholderText(i18n.tr("php.ext_filter"))
        self.ext_table.setHorizontalHeaderLabels(
            [
                i18n.tr("php.ext_col.name"),
                i18n.tr("php.ext_col.status"),
                i18n.tr("php.ext_col.note"),
                i18n.tr("php.ext_col.switch"),
            ]
        )
        self._mods_lbl.setText(i18n.tr("php.modules_label"))
        self._deps_tabs.setTabText(0, i18n.tr("php.tab.ext"))
        self._deps_tabs.setTabText(1, i18n.tr("php.tab.mods"))
        self._refresh_ext_btn.setText(i18n.tr("common.reload"))
        self._refresh_ext_btn.setToolTip(i18n.tr("php.reload_ext_tip"))
        self._discard_btn.setText(i18n.tr("php.discard"))
        self._discard_btn.setToolTip(i18n.tr("php.discard_tip"))
        self.save_ext_btn.setText(i18n.tr("php.save_restart"))
        self.save_ext_btn.setToolTip(i18n.tr("php.save_restart_tip"))
        self._deps_hint.setText(i18n.tr("php.deps_hint"))
        self.download.retranslate()
        self.refresh()

    # ---------- 刷新 ----------

    @staticmethod
    def _reset_cell_widgets(table: QTableWidget, registry: list) -> None:
        """清掉上一轮的单元格控件，避免新旧徽标/按钮叠在同一格。

        Qt 的 setRowCount() 和 setCellWidget(row, col, None) 都只解除索引关联，
        旧控件仍挂在 viewport 上并会被绘制出来，必须显式隐藏 + 释放。
        """
        for r, c, widget in registry:
            table.setCellWidget(r, c, None)
            widget.hide()
            widget.deleteLater()
        registry.clear()

    def refresh(self) -> None:
        selected = self._selected()
        installed = self.mgr.installed()
        active = self.mgr.active()
        latest = max(installed, key=_version_key) if installed else None
        self._reset_cell_widgets(self.list, self._list_widgets)
        self.list.setRowCount(len(installed))
        for i, version in enumerate(installed):
            is_active = version == active
            ver_item = QTableWidgetItem(version)
            font = ver_item.font()
            if is_active:
                font.setBold(True)
                ver_item.setToolTip(i18n.tr("php.row.current_tip"))
            else:
                # 用主题里的链接色 + 下划线提示「可点击切换」
                font.setUnderline(True)
                ver_item.setToolTip(i18n.tr("php.row.switch_tip", version=version))
                ver_item.setForeground(
                    QBrush(self.list.palette().color(QPalette.ColorRole.Link))
                )
            ver_item.setFont(font)
            self.list.setItem(i, 0, ver_item)
            # 状态列：徽标容器，最高版本额外挂 LATEST
            state_box = QWidget()
            state_row = QHBoxLayout(state_box)
            state_row.setContentsMargins(4, 0, 4, 0)
            state_row.setSpacing(6)
            state_row.addWidget(
                badge(
                    i18n.tr("home.php_current_use" if is_active else "common.installed"),
                    "blue" if is_active else "gray",
                )
            )
            if version == latest:
                state_row.addWidget(badge("LATEST", "blue"))
            state_row.addStretch(1)
            self.list.setCellWidget(i, 1, state_box)
            self._list_widgets.append((i, 1, state_box))
            self.list.setItem(i, 2, QTableWidgetItem("NTS x64 · CLI / FastCGI"))
            try:
                port_chip = f"   :{self.mgr.cgi_port(version)}"
            except Exception:  # noqa: BLE001 — 端口换算失败就只显示路径
                port_chip = ""
            self.list.setItem(i, 3, QTableWidgetItem(f"{self.mgr.versions_dir / version}{port_chip}"))
            ini = self.mgr.ini_path(version)
            self.list.setItem(i, 4, QTableWidgetItem(ini.name if ini else "—"))
            # 行内操作：使用紧凑 ghost 按钮，避免在表格列中被裁切
            ops = QWidget()
            ops_row = QHBoxLayout(ops)
            ops_row.setContentsMargins(6, 0, 6, 0)
            ops_row.setSpacing(6)
            cfg_btn = ghost(i18n.tr("php.row.cfg"))
            cfg_btn.setMinimumWidth(44)
            cfg_btn.setToolTip(i18n.tr("php.row.cfg_tip", version=version))
            cfg_btn.clicked.connect(
                lambda _checked=False, v=version: self._open_ini_for(v)
            )
            use_row_btn = ghost(i18n.tr("php.row.enable"))
            use_row_btn.setMinimumWidth(44)
            use_row_btn.setEnabled(not is_active)
            use_row_btn.setToolTip(
                i18n.tr("php.row.current_tip")
                if is_active
                else i18n.tr("php.row.use_tip", version=version)
            )
            use_row_btn.clicked.connect(lambda _checked=False, v=version: self.switch_to(v))
            ops_row.addWidget(cfg_btn)
            ops_row.addWidget(use_row_btn)
            self.list.setCellWidget(i, 5, ops)
            self._list_widgets.append((i, 5, ops))

        if selected in installed:
            self.list.selectRow(installed.index(selected))
        elif installed:
            self.list.selectRow(0)
        self.active.setText(
            i18n.tr("php.active_fmt", version=self.mgr.active() or i18n.tr("common.unselected"))
        )

        current = self.major.currentText()
        self.major.blockSignals(True)
        self.major.clear()
        self.major.addItems(self.mgr.majors)
        if current:
            idx = self.major.findText(current)
            if idx >= 0:
                self.major.setCurrentIndex(idx)
        self.major.blockSignals(False)
        self._load_detail()

    def _selected(self) -> str | None:
        row = self.list.currentRow()
        if row < 0:
            return None
        item = self.list.item(row, 0)
        return item.text() if item else None

    def _load_detail(self) -> None:
        version = self._selected()
        self.modules.clear()
        self.ext_table.setEnabled(version is not None)
        if not version:
            self.detail_title.setText(i18n.tr("php.detail_empty"))
            self.modules_info.setText(i18n.tr("php.modules_empty"))
            self.port_edit.clear()
            self.port_edit.setEnabled(False)
            self._port_apply_btn.setEnabled(False)
            self._port_auto_btn.setEnabled(False)
            self._ext_states = {}
            self._ext_dirty.clear()
            self._fill_ext_table()
            return
        self.detail_title.setText(f"PHP {version}")
        try:
            self.port_edit.setText(str(self.mgr.cgi_port(version)))
        except Exception:  # noqa: BLE001 — 端口分配失败时留空让用户自行指定
            self.port_edit.clear()
        self.port_edit.setEnabled(True)
        self._port_apply_btn.setEnabled(True)
        self._port_auto_btn.setEnabled(True)

        enabled = self.editor.enabled_extensions(version)
        self._ext_states = {ext.name: ext.name in enabled for ext in EXTENSIONS}
        self._ext_dirty.clear()
        self._fill_ext_table()

        modules = self._modules_cache.get(version)
        if modules is None:
            modules = self.editor.runtime_modules(version) or []
            self._modules_cache[version] = modules
        if modules:
            self.modules.addItems(modules)
            self.modules_info.setText(i18n.tr("php.modules_loaded", n=len(modules)))
            self.modules.setCurrentIndex(0)
        else:
            self.modules_info.setText(i18n.tr("php.modules_failed"))

    def _fill_ext_table(self) -> None:
        """按筛选词重建扩展行；状态列始终是文本，测试与筛选都依赖它。"""
        needle = self._ext_filter.strip().lower()
        rows = [
            ext for ext in EXTENSIONS
            if not needle or needle in ext.name.lower() or needle in ext.note.lower()
        ]
        self._reset_cell_widgets(self.ext_table, self._ext_widgets)
        self.ext_table.setRowCount(0)
        self.ext_table.setRowCount(len(rows) or 1)
        if not rows:
            self.ext_table.setItem(0, 0, QTableWidgetItem("—"))
            self.ext_table.setItem(0, 1, QTableWidgetItem("—"))
            self.ext_table.setItem(0, 2, QTableWidgetItem(i18n.tr("php.no_match_ext")))
            return
        for r, ext in enumerate(rows):
            on = bool(self._ext_states.get(ext.name, False))
            self.ext_table.setItem(r, 0, QTableWidgetItem(ext.name))
            self.ext_table.setItem(
                r, 1, QTableWidgetItem(i18n.tr("common.enabled" if on else "common.disabled"))
            )
            self.ext_table.setItem(
                r, 2, QTableWidgetItem(ext.note or i18n.tr("php.official_ext", dll=ext.dll))
            )
            sw = Switch()
            sw.blockSignals(True)
            sw.setChecked(on)
            sw.blockSignals(False)
            sw.toggled.connect(
                lambda checked, name=ext.name, row=r: self._on_ext_toggled(name, row, checked)
            )
            self.ext_table.setCellWidget(r, 3, sw)
            self._ext_widgets.append((r, 3, sw))

    def _on_filter_changed(self, text: str) -> None:
        self._ext_filter = text or ""
        self._fill_ext_table()

    def _on_ext_toggled(self, name: str, row: int, checked: bool) -> None:
        self._ext_states[name] = bool(checked)
        self._ext_dirty.add(name)
        item = self.ext_table.item(row, 1)
        if item is not None:
            item.setText(i18n.tr("common.enabled" if checked else "common.disabled"))

    # ---------- 扩展编辑闭环 ----------

    def discard_changes(self) -> None:
        """稿面「丢弃更改」：重新读取 php.ini，复位所有开关。"""
        self._load_detail()
        self._status(i18n.tr("php.msg.discarded"))

    def _work_save_extensions(self, version: str, states: dict[str, bool]):
        """线程安全：写 php.ini（失败抛异常）+ 重启 FastCGI（失败只带警告）。"""
        backup = self.editor.set_extensions(version, states)
        try:
            restarted = self._cgi_manager().restart_all()
        except Exception as exc:  # noqa: BLE001 — 配置已保存，重启失败单独提示
            return backup, [], str(exc)
        return backup, restarted, ""

    def _apply_save_extensions(self, version: str, states: dict[str, bool], payload: object) -> None:
        backup, restarted, warn = payload if isinstance(payload, tuple) else (None, [], "")
        names = "、".join(sorted(states))
        events.publish(
            "SUCCESS", "php",
            f"PHP {version} 扩展已保存（{names}）；备份 {backup.name if backup else '—'}",
        )
        if warn:
            events.publish("WARN", "php", f"FastCGI 重启未完成：{warn}")
        self._ext_dirty.clear()
        self._load_detail()
        msg = i18n.tr("php.msg.ext_saved", n=len(states), restarted=len(restarted))
        self._status(msg)
        events.publish("SUCCESS", "php", msg)

    def _fail_save_extensions(self, version: str, message: str) -> None:
        events.publish("ERROR", "php", f"保存 PHP {version} 扩展失败：{message}")
        _err(self, i18n.tr("common.save_failed"), message)

    def save_extensions(self) -> None:
        """稿面「保存修改并重启 FastCGI」：一次写入 php.ini + 重启 php-cgi。"""
        version = self._selected()
        if not version:
            QMessageBox.information(self, i18n.tr("common.tip"), i18n.tr("php.msg.select_version"))
            return
        if not self._ext_dirty:
            self._status(i18n.tr("common.no_changes"))
            return
        states = {name: self._ext_states[name] for name in self._ext_dirty}
        try:
            payload = self._work_save_extensions(version, states)
        except Exception as exc:  # noqa: BLE001
            self._fail_save_extensions(version, str(exc))
            return
        self._apply_save_extensions(version, states, payload)

    def _on_save_extensions_clicked(self) -> None:
        version = self._selected()
        if not version:
            QMessageBox.information(self, i18n.tr("common.tip"), i18n.tr("php.msg.select_version"))
            return
        if not self._ext_dirty:
            self._status(i18n.tr("common.no_changes"))
            return
        states = {name: self._ext_states[name] for name in self._ext_dirty}
        self.busy_run(
            i18n.tr("busy.php_ext_save"),
            lambda: self._work_save_extensions(version, states),
            apply=lambda payload: self._apply_save_extensions(version, states, payload),
            on_error=lambda msg: self._fail_save_extensions(version, msg),
            buttons=(self.save_ext_btn,),
            detail=f"php {version}",
        )

    # ---------- 操作 ----------

    def _status(self, text: str, timeout: int = 5000) -> None:
        try:
            self.window().statusBar().showMessage(text, timeout)
        except Exception:  # noqa: BLE001
            pass

    def _cgi_manager(self) -> CgiManager:
        """复用主窗口站点页持有的 CgiManager。

        这里原来每次 new 一个临时实例，_procs 是空的，重启 FastCGI 时不会
        停掉旧进程，直接又拉起一组 —— 同一个端口上会越堆越多 php-cgi。
        页面单独使用（测试 / 脱离主窗口）时回退到自建实例。
        """
        cgi = getattr(getattr(self.window(), "site_page", None), "cgi", None)
        if cgi is not None and hasattr(cgi, "restart_all"):
            return cgi
        return CgiManager()

    def _work_change_port(self, version: str, port: int | None):
        return self._cgi_manager().change_port(version, port)

    def _apply_change_port(self, payload: object) -> None:
        result = payload if isinstance(payload, dict) else {}
        self.refresh()
        self.changed.emit()
        self.port_changed.emit(result.get("version", ""), int(result.get("new_port", 0)))
        msg = i18n.tr(
            "php.msg.port_changed",
            version=result.get("version", ""),
            old=result.get("old_port", ""),
            new=result.get("new_port", ""),
            sites=len(result.get("sites") or []),
        )
        self._status(msg)
        events.publish("SUCCESS", "php", msg)

    def _fail_change_port(self, version: str, message: str) -> None:
        events.publish("ERROR", "php", f"PHP {version} 端口修改失败：{message}")
        _err(self, i18n.tr("php.msg.port_fail"), message)
        self._load_detail()

    def change_port(self, port: int | None = ...) -> None:
        """改当前版本 FastCGI 端口：核心层会同步 config.yaml、站点片段、Nginx 与 php-cgi。

        port=None 表示自动挑一个真实可绑定的端口；不传参则读输入框。
        """
        version = self._selected()
        if not version:
            QMessageBox.information(self, i18n.tr("common.tip"), i18n.tr("php.msg.select_version"))
            return
        if port is ...:
            raw = self.port_edit.text().strip()
            if not raw.isdigit():
                QMessageBox.warning(self, i18n.tr("common.tip"), i18n.tr("php.msg.port_invalid"))
                return
            port = int(raw)
        try:
            result = self._work_change_port(version, port)
        except Exception as exc:  # noqa: BLE001
            self._fail_change_port(version, str(exc))
            return
        self._apply_change_port(result)

    def _on_change_port_clicked(self, port: int | None = ...) -> None:
        version = self._selected()
        if not version:
            QMessageBox.information(self, i18n.tr("common.tip"), i18n.tr("php.msg.select_version"))
            return
        if port is ...:
            raw = self.port_edit.text().strip()
            if not raw.isdigit():
                QMessageBox.warning(self, i18n.tr("common.tip"), i18n.tr("php.msg.port_invalid"))
                return
            port = int(raw)
        self.busy_run(
            i18n.tr("busy.php_port"),
            lambda: self._work_change_port(version, port),
            apply=self._apply_change_port,
            on_error=lambda msg: self._fail_change_port(version, msg),
            buttons=(self._port_apply_btn, self._port_auto_btn),
            detail=f"php {version}",
        )

    def _open_ini_for(self, version: str) -> None:
        self.view_ini_requested.emit(version)

    def _use(self, version: str) -> None:
        """切换当前版本的唯一实现：写配置 -> 刷新 -> 广播 -> 事件/提示。"""
        try:
            self.mgr.use(version)
        except Exception as exc:  # noqa: BLE001
            _err(self, i18n.tr("php.msg.switch_fail"), exc)
            return
        self.refresh()
        self.changed.emit()
        msg = i18n.tr("php.msg.switched", version=version)
        events.publish("SUCCESS", "php", msg)
        # 瞬态提示会盖住常驻状态栏，缩短到 2.5 秒让实时状态尽快回到左下角
        self._status(msg, 2500)

    def switch_to(self, version: str) -> None:
        """对外统一入口：行内按钮、版本号点击、状态栏下拉都走这里。"""
        self._use(version)

    def _on_version_cell_clicked(self, row: int, column: int) -> None:
        """点版本号列即切换；点其它列只选中查看扩展，不改变当前版本。"""
        if column != 0:
            return
        item = self.list.item(row, 0)
        if item is None:
            return
        version = item.text()
        if version == self.mgr.active():
            return
        self.switch_to(version)

    def use(self) -> None:
        version = self._selected()
        if not version:
            return
        self.switch_to(version)

    def _on_use_clicked(self) -> None:
        """按钮槽：切换当前版本（短任务，按钮内联 loading）。"""
        self.busy_sync(
            i18n.tr("busy.php_switch"),
            self.use,
            buttons=(self._use_btn,),
            overlay=False,
        )

    def view_ini(self) -> None:
        """打开选中版本的 php.ini 配置页。"""
        version = self._selected()
        if not version:
            QMessageBox.information(self, i18n.tr("common.tip"), i18n.tr("php.msg.select_ini"))
            return
        self.view_ini_requested.emit(version)

    def _confirm_remove(self, version: str) -> bool:
        others = [v for v in self.mgr.installed() if v != version]
        tip = i18n.tr("php.msg.delete_confirm", version=version)
        if version == self.mgr.active():
            fallback = f"PHP {others[0]}" if others else i18n.tr("common.unselected")
            tip += i18n.tr("php.msg.delete_fallback", fallback=fallback)
        return (
            QMessageBox.question(self, i18n.tr("common.delete"), tip)
            == QMessageBox.StandardButton.Yes
        )

    def _work_remove(self, version: str) -> list:
        # GUI 侧先优雅停掉自己跟踪的进程，core.remove 再按目录兜底清孤儿
        self._cgi_manager().stop_version(version)
        return self.mgr.remove(version)

    def _apply_remove(self, version: str, payload: object) -> None:
        stopped = payload if isinstance(payload, list) else []
        self._modules_cache.pop(version, None)
        msg = i18n.tr("php.msg.deleted", version=version)
        if stopped:
            msg += i18n.tr("php.msg.deleted_stopped", n=len(stopped))
        events.publish("WARN", "php", msg)
        self.refresh()
        self.changed.emit()
        self._status(msg)

    def _fail_remove(self, version: str, message: str) -> None:
        events.publish("ERROR", "php", f"删除 PHP {version} 失败：{message}")
        _err(self, i18n.tr("common.delete_failed"), message)
        # 目录可能只删了一部分，刷新列表避免继续显示已不存在的版本
        self.refresh()

    def remove(self) -> None:
        version = self._selected()
        if not version:
            return
        if not self._confirm_remove(version):
            return
        try:
            stopped = self._work_remove(version)
        except Exception as exc:  # noqa: BLE001
            self._fail_remove(version, str(exc))
            return
        self._apply_remove(version, stopped)

    def _on_remove_clicked(self) -> None:
        version = self._selected()
        if not version:
            return
        if not self._confirm_remove(version):
            return
        self.busy_run(
            i18n.tr("busy.php_remove"),
            lambda: self._work_remove(version),
            apply=lambda payload: self._apply_remove(version, payload),
            on_error=lambda msg: self._fail_remove(version, msg),
            buttons=(self.remove_btn,),
            detail=f"php {version}",
        )

    def _confirm_prune(self) -> bool:
        """算出清理计划并让用户确认；没有可清理项或用户取消时返回 False。"""
        plan = [g for g in build_plan(self.mgr) if g["remove"]]
        if not plan:
            QMessageBox.information(
                self, i18n.tr("php.msg.prune_title"), i18n.tr("php.msg.prune_none")
            )
            return False
        lines = [
            i18n.tr(
                "php.msg.prune_line",
                major=g["major"],
                keep=g["keep"],
                remove="、".join(g["remove"]),
            )
            for g in plan
        ]
        text = i18n.tr("php.msg.prune_confirm", lines="\n".join(lines))
        return (
            QMessageBox.question(self, i18n.tr("php.msg.prune_title"), text)
            == QMessageBox.StandardButton.Yes
        )

    def _work_prune(self) -> list:
        return prune(php=self.mgr)

    def _apply_prune(self, payload: object) -> None:
        reports = payload if isinstance(payload, list) else []
        for item in reports:
            if item["status"] == "已清理":
                msg = f"PHP {item['old']} 已清理：配置与依赖已继承到 {item['new']}"
                if item["stopped"]:
                    msg += f"，停止 {len(item['stopped'])} 个 php-cgi"
                if item.get("skipped"):
                    msg += f"；跳过无效扩展 {'、'.join(item['skipped'])}"
                events.publish("WARN", "php", msg)
            else:
                events.publish(
                    "ERROR", "php",
                    f"PHP {item['old']} 清理失败（{item['status']}）："
                    f"{item.get('error', '')}；旧版本已保留",
                )
        done = [i for i in reports if i["status"] == "已清理"]
        self.refresh()
        self.changed.emit()
        self._status(
            i18n.tr("php.msg.prune_done", n=len(done)) if done else i18n.tr("php.msg.prune_zero")
        )

    def prune_old_versions(self) -> None:
        """稿面外的运维规则：每个主版本只保留最新补丁版，旧版先继承再删。"""
        if not self._confirm_prune():
            return
        self._apply_prune(self._work_prune())

    def _on_prune_clicked(self) -> None:
        if not self._confirm_prune():
            return
        self.busy_run(
            i18n.tr("busy.php_prune"),
            self._work_prune,
            apply=self._apply_prune,
            err_title=i18n.tr("php.msg.prune_title"),
            buttons=(self.prune_btn,),
        )

    def install_latest(self) -> None:
        major = self.major.currentText()
        if not major:
            return
        self._start(
            DownloadTask(
                lambda progress, cancel: self._install_latest(major, progress, cancel)
            ),
            i18n.tr("php.msg.latest_label", major=major),
        )

    def _install_latest(self, major: str, progress, cancel) -> str:
        version = self.mgr.install_latest(major, progress=progress, cancel=cancel)
        self.mgr.use(version)
        return version

    def browse_available(self) -> None:
        try:
            available = self.mgr.available(refresh=True)
        except Exception as exc:  # noqa: BLE001
            _err(self, i18n.tr("php.msg.fetch_fail"), exc)
            return
        if not available:
            QMessageBox.warning(self, i18n.tr("common.tip"), i18n.tr("php.msg.no_nts"))
            return
        installed = set(self.mgr.installed())
        tag = i18n.tr("php.msg.installed_tag")
        items = [f"{v}  {tag if v in installed else ''}" for v in _sorted_versions(available)]
        from PyQt6.QtWidgets import QInputDialog

        text, ok = QInputDialog.getItem(
            self,
            i18n.tr("php.msg.available_title"),
            i18n.tr("php.msg.available_prompt"),
            items,
            0,
            False,
        )
        if not ok or not text:
            return
        version = text.split()[0]
        if version in installed:
            QMessageBox.information(
                self, i18n.tr("common.tip"), i18n.tr("php.msg.already_installed", version=version)
            )
            return
        url = available[version]
        self._start(
            DownloadTask(lambda progress, cancel: self._install(version, url, progress, cancel)),
            f"PHP {version}",
        )

    def _install(self, version: str, url: str, progress, cancel) -> str:
        self.mgr.install(version, url=url, progress=progress, cancel=cancel)
        self.mgr.use(version)
        return version

    def _start(self, task: DownloadTask, label: str) -> None:
        if self.download.task is not None and self.download.task.isRunning():
            QMessageBox.information(self, i18n.tr("common.tip"), i18n.tr("common.download_busy"))
            return
        task.done.connect(lambda version: self._finished(version))
        task.failed.connect(lambda msg: self._failed(msg))
        self.download.start(task)
        self.download.bar.setFormat(i18n.tr("php.msg.preparing", label=label))

    def _finished(self, version: str) -> None:
        self._modules_cache.pop(version, None)
        events.publish("SUCCESS", "php", f"PHP {version} 已安装并切换为当前版本")
        # 同主版本的旧补丁版：配置/依赖继承到新版后直接清理
        cleaned = []
        try:
            major = ".".join(version.split(".")[:2])
            for item in prune(major=major, php=self.mgr):
                if item["status"] == "已清理":
                    cleaned.append(item)
                    msg = f"PHP {item['old']} 已清理：配置与依赖已继承到 {item['new']}"
                    if item.get("skipped"):
                        msg += f"；跳过无效扩展 {'、'.join(item['skipped'])}"
                    events.publish("WARN", "php", msg)
                else:
                    events.publish(
                        "ERROR", "php",
                        f"PHP {item['old']} 自动清理失败（{item['status']}）："
                        f"{item.get('error', '')}；旧版本已保留",
                    )
        except Exception as exc:  # noqa: BLE001 — 清理失败不能让安装看起来失败
            events.publish("WARN", "php", f"旧版本自动清理未完成：{exc}")
        self.refresh()
        self.changed.emit()
        tip = i18n.tr("php.msg.install_done", version=version)
        if cleaned:
            tip += i18n.tr("php.msg.install_pruned", n=len(cleaned))
        QMessageBox.information(self, i18n.tr("php.msg.install_done_title"), tip)

    def _failed(self, msg: str) -> None:
        self.download.reset(i18n.tr("common.failed"))
        events.publish("ERROR", "php", f"下载/安装失败：{msg}")
        _err(self, i18n.tr("php.msg.install_fail"), Exception(msg))


def _sorted_versions(available: dict[str, str]) -> list[str]:
    return sorted(available, key=_version_key, reverse=True)


def _err(parent, title: str, exc: Exception) -> None:
    QMessageBox.critical(parent, title, str(exc))
