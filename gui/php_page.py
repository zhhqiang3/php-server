"""PHP 页：已装版本队列、下载安装、扩展编辑与 FastCGI 重启。

对齐 Stitch 导出的 php_php_nginx 稿：版本表带「架构 / SAPI」「安装目录及监听端口」
和行内操作，下半区是带 Switch 的扩展卡片列表 + 运行时模块，底部「丢弃更改 /
保存修改并重启 FastCGI」形成编辑闭环。稿面里的 LATEST、扩展版本号等示意值用
真实数据（版本排序、dll 文件名、php -m）代替，不写死假版本号。
"""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QPalette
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

from core import events
from core.cgi_manager import CgiManager
from core.ini_editor import EXTENSIONS, IniEditor
from core.php_manager import PHPManager, _version_key
from core.version_pruner import build_plan, prune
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


class PhpPage(QWidget):
    changed = pyqtSignal()
    view_ini_requested = pyqtSignal(str)  # 请求打开某个版本的 php.ini 配置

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
            ["版本号", "状态", "架构 / SAPI", "安装目录及监听端口", "php.ini", "操作"]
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

        self.active = QLabel("当前版本：未选择")
        self.active.setStyleSheet("background: transparent; border: none;")

        use_btn = QPushButton("设为当前")
        use_btn.setToolTip("将所选版本设为当前使用的 PHP")
        use_btn.clicked.connect(self.use)
        ini_btn = primary("编辑配置", "打开该版本的 php.ini 设置")
        ini_btn.clicked.connect(self.view_ini)
        self.remove_btn = danger("删除")
        self.remove_btn.setToolTip("删除所选 PHP 版本")
        self.remove_btn.clicked.connect(self.remove)
        # --- 版本操作 + 下载安装合并成一条紧凑控制条，给版本表留出高度 ---
        self.major = QComboBox()
        install_btn = QPushButton("安装新版")
        install_btn.setToolTip("安装所选主版本的最新补丁版")
        install_btn.clicked.connect(self.install_latest)
        self.prune_btn = QPushButton("清理旧版")
        self.prune_btn.setToolTip(
            "每个主版本只保留最新补丁版：旧版配置与依赖先继承到新版，再删除旧版"
        )
        self.prune_btn.clicked.connect(self.prune_old_versions)
        self.download = DownloadBar()
        controls = QHBoxLayout()
        controls.setContentsMargins(10, 8, 10, 8)
        controls.setSpacing(8)
        controls.addWidget(self.remove_btn)
        controls.addWidget(use_btn)
        controls.addWidget(ini_btn)
        controls.addWidget(QLabel("主版本"))
        controls.addWidget(self.major)
        controls.addWidget(install_btn)
        controls.addWidget(self.prune_btn)
        controls.addStretch(1)

        version_card = card_panel()
        version_layout = QVBoxLayout(version_card)
        version_layout.setContentsMargins(0, 0, 0, 0)
        version_layout.setSpacing(0)
        info_row = QHBoxLayout()
        info_row.setContentsMargins(10, 8, 10, 4)
        info_row.setSpacing(8)
        info_row.addWidget(section_title("已安装运行版本"))
        info_row.addWidget(self.active)
        info_row.addStretch(1)
        version_layout.addLayout(info_row)
        self.list.setMinimumHeight(100)
        version_layout.addWidget(self.list, 1)
        version_layout.addLayout(controls)
        version_layout.addWidget(self.download)
        version_hint = QLabel(
            "提示：点击版本号或「启用」即可切换版本；双击行打开 php.ini；"
            "每版本独占 fastcgi 端口（8.3→9803、8.4→9804）"
        )
        version_hint.setWordWrap(True)
        version_hint.setStyleSheet(
            "color: #8b8b8b; background: transparent; border: none; padding: 0 10px 8px;"
        )
        version_layout.addWidget(version_hint)

        # --- 依赖与扩展（稿面：卡片式扩展列表 + 运行时模块）---
        self.detail_title = QLabel("选择一个版本查看依赖与扩展")
        self.detail_title.setStyleSheet("font-weight: 600; background: transparent; border: none;")

        self.ext_filter_edit = QLineEdit()
        self.ext_filter_edit.setPlaceholderText("筛选扩展（如 mysql、gd）…")
        self.ext_filter_edit.setClearButtonEnabled(True)
        self.ext_filter_edit.textChanged.connect(self._on_filter_changed)

        self.ext_table = QTableWidget(0, 4)
        self.ext_table.setHorizontalHeaderLabels(["扩展", "状态", "说明", "开关"])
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
        self.modules_info = QLabel("运行时模块：选择版本后显示")
        self.modules_info.setWordWrap(True)
        self.modules_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        mods_row = QHBoxLayout()
        mods_row.setContentsMargins(12, 0, 12, 12)
        mods_row.setSpacing(8)
        mods_row.addWidget(QLabel("运行时模块（php -m）"))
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

        deps_tabs = QTabWidget()
        deps_tabs.addTab(ext_tab, "php.ini 扩展")
        deps_tabs.addTab(mods_tab, "运行时已加载模块 (php -m)")

        refresh_ext_btn = QPushButton("重载")
        refresh_ext_btn.setToolTip("丢弃未保存的改动，重新读取 php.ini")
        refresh_ext_btn.clicked.connect(self.discard_changes)
        discard_btn = QPushButton("丢弃")
        discard_btn.setToolTip("放弃未保存的扩展更改")
        discard_btn.clicked.connect(self.discard_changes)
        self.save_ext_btn = primary("保存并重启")
        self.save_ext_btn.setToolTip("写入 php.ini（自动备份）并按站点重启全部 php-cgi")
        self.save_ext_btn.clicked.connect(self.save_extensions)

        deps_card = card_panel()
        deps_layout = QVBoxLayout(deps_card)
        deps_layout.setContentsMargins(12, 12, 12, 10)
        deps_layout.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(self.detail_title)
        head.addStretch(1)
        head.addWidget(self.ext_filter_edit, 1)
        head.addWidget(refresh_ext_btn)
        deps_layout.addLayout(head)
        deps_layout.addWidget(deps_tabs, 1)
        deps_hint = QLabel("开关修改后需保存 php.ini 生效；保存会一次性写入并重启 FastCGI")
        deps_hint.setStyleSheet("color: #8b8b8b; background: transparent; border: none;")
        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addWidget(deps_hint)
        footer.addStretch(1)
        footer.addWidget(discard_btn)
        footer.addWidget(self.save_ext_btn)
        deps_layout.addLayout(footer)

        # --- 标题栏 ---
        self.header = PageHeader("PHP", "多版本安装、切换与扩展管理及底层进程调配")
        self.header.add_tag("CLI / FastCGI")
        all_btn = QPushButton("全部版本")
        all_btn.setToolTip("查看全部可下载的 PHP 版本")
        all_btn.clicked.connect(self.browse_available)
        add_btn = primary("安装新版")
        add_btn.setToolTip("安装所选主版本的最新补丁版")
        add_btn.clicked.connect(self.install_latest)
        self.header.add_actions([all_btn, add_btn])

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        layout.addWidget(self.header)
        layout.addWidget(version_card, 2)
        layout.addWidget(deps_card, 3)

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
                ver_item.setToolTip("当前使用的版本")
            else:
                # 用主题里的链接色 + 下划线提示「可点击切换」
                font.setUnderline(True)
                ver_item.setToolTip(f"点击切换为当前版本 PHP {version}")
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
                badge("当前使用" if is_active else "已安装", "blue" if is_active else "gray")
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
            cfg_btn = ghost("配置")
            cfg_btn.setFixedWidth(44)
            cfg_btn.setToolTip(f"打开 PHP {version} 的 php.ini")
            cfg_btn.clicked.connect(
                lambda _checked=False, v=version: self._open_ini_for(v)
            )
            use_row_btn = ghost("启用")
            use_row_btn.setFixedWidth(44)
            use_row_btn.setEnabled(not is_active)
            use_row_btn.setToolTip(
                "当前使用的版本" if is_active else f"切换当前 PHP 为 {version}"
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
        self.active.setText(f"当前版本：{self.mgr.active() or '未选择'}")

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
            self.detail_title.setText("选择一个版本查看依赖与扩展")
            self.modules_info.setText("运行时模块：选择版本后显示")
            self._ext_states = {}
            self._ext_dirty.clear()
            self._fill_ext_table()
            return
        self.detail_title.setText(f"PHP {version}")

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
            self.modules_info.setText(f"{len(modules)} 个模块已加载（内置 + 已启用的扩展）")
            self.modules.setCurrentIndex(0)
        else:
            self.modules_info.setText("无法运行 php -m（文件缺失或执行失败）")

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
            self.ext_table.setItem(0, 2, QTableWidgetItem("没有匹配的扩展"))
            return
        for r, ext in enumerate(rows):
            on = bool(self._ext_states.get(ext.name, False))
            self.ext_table.setItem(r, 0, QTableWidgetItem(ext.name))
            self.ext_table.setItem(r, 1, QTableWidgetItem("已启用" if on else "未启用"))
            self.ext_table.setItem(r, 2, QTableWidgetItem(ext.note or f"{ext.dll} · PHP 官方扩展"))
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
            item.setText("已启用" if checked else "未启用")

    # ---------- 扩展编辑闭环 ----------

    def discard_changes(self) -> None:
        """稿面「丢弃更改」：重新读取 php.ini，复位所有开关。"""
        self._load_detail()
        self._status("扩展改动已丢弃")

    def save_extensions(self) -> None:
        """稿面「保存修改并重启 FastCGI」：一次写入 php.ini + 重启 php-cgi。"""
        version = self._selected()
        if not version:
            QMessageBox.information(self, "提示", "请先选择要配置的 PHP 版本")
            return
        if not self._ext_dirty:
            self._status("没有改动")
            return
        states = {name: self._ext_states[name] for name in self._ext_dirty}
        try:
            backup = self.editor.set_extensions(version, states)
        except Exception as exc:  # noqa: BLE001
            events.publish("ERROR", "php", f"保存 PHP {version} 扩展失败：{exc}")
            _err(self, "保存失败", exc)
            return
        names = "、".join(sorted(states))
        events.publish(
            "SUCCESS", "php",
            f"PHP {version} 扩展已保存（{names}）；备份 {backup.name if backup else '—'}",
        )
        restarted = []
        try:
            restarted = self._cgi_manager().restart_all()
        except Exception as exc:  # noqa: BLE001 — 配置已保存，重启失败单独提示
            events.publish("WARN", "php", f"FastCGI 重启未完成：{exc}")
        self._ext_dirty.clear()
        self._load_detail()
        msg = f"已保存 {len(states)} 项扩展并重启 {len(restarted)} 个 FastCGI 后端"
        self._status(msg)
        events.publish("SUCCESS", "php", msg)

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

    def _open_ini_for(self, version: str) -> None:
        self.view_ini_requested.emit(version)

    def _use(self, version: str) -> None:
        """切换当前版本的唯一实现：写配置 -> 刷新 -> 广播 -> 事件/提示。"""
        try:
            self.mgr.use(version)
        except Exception as exc:  # noqa: BLE001
            _err(self, "切换失败", exc)
            return
        self.refresh()
        self.changed.emit()
        events.publish("SUCCESS", "php", f"当前 PHP 已切换为 {version}")
        # 瞬态提示会盖住常驻状态栏，缩短到 2.5 秒让实时状态尽快回到左下角
        self._status(f"当前 PHP 已切换为 {version}", 2500)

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

    def view_ini(self) -> None:
        """打开选中版本的 php.ini 配置页。"""
        version = self._selected()
        if not version:
            QMessageBox.information(self, "提示", "请先在列表中选择要查看配置的版本")
            return
        self.view_ini_requested.emit(version)

    def remove(self) -> None:
        version = self._selected()
        if not version:
            return
        others = [v for v in self.mgr.installed() if v != version]
        tip = (
            f"删除 PHP {version}？\n\n"
            "会先停止该版本正在运行的 php-cgi 进程，再删除整个版本目录。"
        )
        if version == self.mgr.active():
            fallback = f"PHP {others[0]}" if others else "未选择"
            tip += f"\n它是当前版本，删除后会自动切换到 {fallback}。"
        if (
            QMessageBox.question(self, "删除", tip)
            != QMessageBox.StandardButton.Yes
        ):
            return
        try:
            # GUI 侧先优雅停掉自己跟踪的进程，core.remove 再按目录兜底清孤儿
            self._cgi_manager().stop_version(version)
            stopped = self.mgr.remove(version)
        except Exception as exc:  # noqa: BLE001
            events.publish("ERROR", "php", f"删除 PHP {version} 失败：{exc}")
            _err(self, "删除失败", exc)
            # 目录可能只删了一部分，刷新列表避免继续显示已不存在的版本
            self.refresh()
            return
        self._modules_cache.pop(version, None)
        msg = f"已删除 PHP {version}"
        if stopped:
            msg += f"（已停止 {len(stopped)} 个 php-cgi 进程）"
        events.publish("WARN", "php", msg)
        self.refresh()
        self.changed.emit()
        self._status(msg)

    def prune_old_versions(self) -> None:
        """稿面外的运维规则：每个主版本只保留最新补丁版，旧版先继承再删。"""
        plan = [g for g in build_plan(self.mgr) if g["remove"]]
        if not plan:
            QMessageBox.information(
                self, "清理旧版本", "每个主版本都已是最新版，没有需要清理的旧版本。"
            )
            return
        lines = [
            f"  PHP {g['major']}：保留 {g['keep']}，删除 {'、'.join(g['remove'])}"
            for g in plan
        ]
        text = (
            "每个主版本只保留最新补丁版。旧版本的 php.ini 配置、启用的扩展、"
            "额外 DLL 和站点绑定会先继承到保留版本，再删除旧版本目录"
            "（会停止该版本的 php-cgi）。\n\n"
            + "\n".join(lines)
            + "\n\n确定继续？"
        )
        if (
            QMessageBox.question(self, "清理旧版本", text)
            != QMessageBox.StandardButton.Yes
        ):
            return
        reports = prune(php=self.mgr)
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
        self._status(f"已清理 {len(done)} 个旧版本" if done else "没有版本被清理")

    def install_latest(self) -> None:
        major = self.major.currentText()
        if not major:
            return
        self._start(
            DownloadTask(
                lambda progress, cancel: self.mgr.install_latest(
                    major, progress=progress, cancel=cancel
                )
            ),
            f"PHP {major} 最新版",
        )

    def browse_available(self) -> None:
        try:
            available = self.mgr.available(refresh=True)
        except Exception as exc:  # noqa: BLE001
            _err(self, "获取版本列表失败", exc)
            return
        if not available:
            QMessageBox.warning(self, "提示", "没有解析到可下载的 NTS x64 版本")
            return
        installed = set(self.mgr.installed())
        items = [f"{v}  {'（已安装）' if v in installed else ''}" for v in _sorted_versions(available)]
        from PyQt6.QtWidgets import QInputDialog

        text, ok = QInputDialog.getItem(self, "可下载版本", "选择要安装的版本：", items, 0, False)
        if not ok or not text:
            return
        version = text.split()[0]
        if version in installed:
            QMessageBox.information(self, "提示", f"PHP {version} 已安装")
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
            QMessageBox.information(self, "提示", "已有下载任务在进行")
            return
        task.done.connect(lambda version: self._finished(version))
        task.failed.connect(lambda msg: self._failed(msg))
        self.download.start(task)
        self.download.bar.setFormat(f"{label}：准备下载…")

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
        tip = f"已安装并切换到 PHP {version}"
        if cleaned:
            tip += f"\n已自动清理 {len(cleaned)} 个同主版本旧补丁版（配置与依赖已继承）"
        QMessageBox.information(self, "安装完成", tip)

    def _failed(self, msg: str) -> None:
        self.download.reset("失败")
        events.publish("ERROR", "php", f"下载/安装失败：{msg}")
        _err(self, "下载/安装失败", Exception(msg))


def _sorted_versions(available: dict[str, str]) -> list[str]:
    return sorted(available, key=_version_key, reverse=True)


def _err(parent, title: str, exc: Exception) -> None:
    QMessageBox.critical(parent, title, str(exc))
