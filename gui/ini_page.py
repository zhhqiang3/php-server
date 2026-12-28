"""php.ini 页：常用设置 + 扩展（可搜索）+ 原始文本（可搜索）。"""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QTextCharFormat, QTextCursor
from PyQt6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core import i18n
from core.ini_editor import COMMON_SETTINGS, EXTENSIONS, IniEditor, Setting
from core.php_manager import PHPManager
from gui.busy import BusyPageMixin
from gui.ui import (
    PageHeader,
    Switch,
    primary,
    row_card,
    section_title,
    title_tag,
)

_HIGHLIGHT = QTextCharFormat()
_HIGHLIGHT.setBackground(QColor(255, 200, 0, 90))
_HIGHLIGHT.setForeground(QColor(0, 0, 0))

# 常用设置的分组（设计稿：资源与上传 / 显示与区域 / 性能）
_SETTING_GROUP: dict[str, str] = {
    "memory_limit": "资源与上传",
    "upload_max_filesize": "资源与上传",
    "post_max_size": "资源与上传",
    "max_execution_time": "资源与上传",
    "max_input_vars": "资源与上传",
    "file_uploads": "资源与上传",
    "date.timezone": "显示与区域",
    "display_errors": "显示与区域",
    "error_reporting": "显示与区域",
    "log_errors": "显示与区域",
    "default_charset": "显示与区域",
    "short_open_tag": "显示与区域",
    "expose_php": "显示与区域",
    "output_buffering": "显示与区域",
    "allow_url_fopen": "显示与区域",
    "cgi.fix_pathinfo": "显示与区域",
    "opcache.enable": "性能",
}
_GROUP_ORDER = ("资源与上传", "显示与区域", "性能")


class _SettingRow:
    def __init__(self, setting: Setting) -> None:
        self.setting = setting
        self.box = QComboBox()
        self.box.setEditable(True)
        self.box.addItems(setting.values)
        self.box.setCurrentText("")
        self.box.setMinimumWidth(220)


class _SearchBar(QWidget):
    """搜索框：回车/输入时触发回调，显示命中计数。"""

    def __init__(self, placeholder: str, on_search) -> None:
        super().__init__()
        self.on_search = on_search
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(placeholder)
        self.edit.setClearButtonEnabled(True)
        self.edit.textChanged.connect(lambda _text: self._changed())
        self.edit.returnPressed.connect(lambda: self._changed(1))

        self.count = QLabel("")
        self.count.setStyleSheet("color: #888;")

        self.prev_btn = QPushButton(i18n.tr("common.prev"))
        self.prev_btn.clicked.connect(lambda: self._changed(-1))
        self.next_btn = QPushButton(i18n.tr("common.next"))
        self.next_btn.clicked.connect(lambda: self._changed(1))

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.edit, 1)
        layout.addWidget(self.count)
        layout.addWidget(self.prev_btn)
        layout.addWidget(self.next_btn)

    def retranslate(self, placeholder: str) -> None:
        self.edit.setPlaceholderText(placeholder)
        self.prev_btn.setText(i18n.tr("common.prev"))
        self.next_btn.setText(i18n.tr("common.next"))

    def _changed(self, nav=None) -> None:
        self.on_search(self.edit.text(), nav)


class IniPage(BusyPageMixin, QWidget):
    """php.ini 配置页。默认不在主窗口里显示，由 PHP 列表的「查看配置」打开。"""

    closed = pyqtSignal()

    def __init__(self, php: PHPManager) -> None:
        super().__init__()
        self.php = php
        self.editor = IniEditor()
        self._rows: dict[str, _SettingRow] = {}
        self._ext_widgets: dict[str, tuple[Switch, QWidget]] = {}  # name -> (开关, 行容器)

        self.version = QComboBox()
        self.version.setMinimumWidth(140)
        self.version.currentTextChanged.connect(self.refresh)
        self._reload_btn = QPushButton(i18n.tr("ini.reload"))
        self._reload_btn.clicked.connect(self.refresh)

        # --- 标题栏：面包屑返回 + 版本切换 ---
        self.header = PageHeader(i18n.tr("ini.title"), i18n.tr("ini.subtitle"))
        self.header.set_breadcrumb(i18n.tr("ini.breadcrumb"), lambda: self.closed.emit())
        self.header.add_action(self.version)
        self.header.add_action(self._reload_btn)

        self._group_labels: dict[str, QLabel] = {}
        self._tabs = QTabWidget()
        self._tabs.addTab(self._build_common_tab(), i18n.tr("ini.tab.common"))
        self._tabs.addTab(self._build_ext_tab(), i18n.tr("ini.tab.ext", n=len(EXTENSIONS)))
        self._tabs.addTab(self._build_raw_tab(), i18n.tr("ini.tab.raw"))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        layout.addWidget(self.header)
        layout.addWidget(self._tabs, 1)

    def retranslate(self) -> None:
        self.header.title.setText(i18n.tr("ini.title"))
        self.header.back_btn.setText(i18n.tr("common.back"))
        self.header.crumb_label.setText(i18n.tr("ini.breadcrumb"))
        self._reload_btn.setText(i18n.tr("ini.reload"))
        self._tabs.setTabText(0, i18n.tr("ini.tab.common"))
        self._tabs.setTabText(1, i18n.tr("ini.tab.ext", n=len(EXTENSIONS)))
        self._tabs.setTabText(2, i18n.tr("ini.tab.raw"))
        for g_key, lbl in self._group_labels.items():
            lbl.setText(i18n.tr(f"ini.group.{g_key}"))
        self._save_common_btn.setText(i18n.tr("ini.save_common"))
        self._reset_common_btn.setText(i18n.tr("ini.reset_file"))
        self._ext_search.retranslate(i18n.tr("php.ext_filter"))
        self._save_ext_btn.setText(i18n.tr("ini.save_ext"))
        for sw in self._ext_boxes.values():
            sw.retranslate()
        self._raw_search.retranslate(i18n.tr("ini.raw_search"))
        self.text.setPlaceholderText(i18n.tr("ini.raw_placeholder"))
        self._save_raw_btn.setText(i18n.tr("ini.save_raw"))
        ver = self.version.currentText()
        if ver:
            self.header.set_subtitle(i18n.tr("ini.subtitle_ver", version=ver))
        else:
            self.header.set_subtitle(i18n.tr("ini.subtitle"))

    def show_version(self, version: str) -> None:
        """打开页面时定位到指定版本。"""
        self.refresh()
        idx = self.version.findText(version)
        if idx >= 0:
            self.version.setCurrentIndex(idx)
        else:
            self._reload()
        self.header.set_subtitle(i18n.tr("ini.subtitle_ver", version=version))

    def _build_common_tab(self) -> QWidget:
        # 设计稿：分组 + 每项一张设置卡片（key 等宽蓝字 + 中文标签 tag + 下拉 + 说明）
        groups: dict[str, list] = {name: [] for name in _GROUP_ORDER}
        for setting in COMMON_SETTINGS:
            groups.setdefault(_SETTING_GROUP.get(setting.key, "其他"), []).append(setting)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(16, 16, 16, 16)
        content_layout.setSpacing(14)

        for group_name, settings in groups.items():
            if not settings:
                continue
            grp_lbl = section_title(i18n.tr(f"ini.group.{group_name}"))
            self._group_labels[group_name] = grp_lbl
            content_layout.addWidget(grp_lbl)
            grid = QGridLayout()
            grid.setHorizontalSpacing(10)
            grid.setVerticalSpacing(10)
            col = 0
            row_idx = 0
            for setting in settings:
                row = _SettingRow(setting)
                self._rows[setting.key] = row

                card = row_card()
                inner = QVBoxLayout(card)
                inner.setContentsMargins(10, 8, 10, 10)
                inner.setSpacing(6)
                key_lbl = QLabel(setting.key)
                key_lbl.setStyleSheet(
                    "font-family: 'Consolas'; color: #3f92d9;"
                    "background: transparent; border: none;"
                )
                title_line = QHBoxLayout()
                title_line.setSpacing(8)
                title_line.addWidget(key_lbl)
                title_line.addWidget(title_tag(setting.label))
                title_line.addStretch(1)
                inner.addLayout(title_line)
                inner.addWidget(row.box)
                if setting.hint:
                    hint = QLabel(setting.hint)
                    hint.setStyleSheet("color: #888; background: transparent; border: none;")
                    hint.setWordWrap(True)
                    inner.addWidget(hint)

                grid.addWidget(card, row_idx, col)
                col += 1
                if col == 2:
                    col = 0
                    row_idx += 1
            content_layout.addLayout(grid)

        self._save_common_btn = primary(i18n.tr("ini.save_common"))
        self._save_common_btn.clicked.connect(self._on_save_common_clicked)
        self._reset_common_btn = QPushButton(i18n.tr("ini.reset_file"))
        self._reset_common_btn.clicked.connect(self.refresh)

        buttons = QHBoxLayout()
        buttons.addWidget(self._save_common_btn)
        buttons.addWidget(self._reset_common_btn)
        buttons.addStretch(1)
        content_layout.addSpacing(8)
        content_layout.addLayout(buttons)
        content_layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(content)
        return scroll

    def _build_ext_tab(self) -> QWidget:
        self._ext_search = _SearchBar(i18n.tr("php.ext_filter"), self._filter_extensions)
        self._ext_boxes: dict[str, Switch] = {}

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(8)
        self._ext_rows: dict[str, QWidget] = {}
        for ext in EXTENSIONS:
            sw = Switch()
            sw.setToolTip(ext.note or ext.dll)
            # Switch 自己在 toggled 里更新文字/样式；保存时统一读 isChecked()
            # 写入 php.ini。这里不要再接一个槽——原来接的 _toggle_ext 并不存在，
            # 点开关会在 PyQt 槽里抛 AttributeError，进程被 abort(0xC0000409)。
            self._ext_boxes[ext.name] = sw

            name = QLabel(ext.name + (f"（{ext.note}）" if ext.note else ""))
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(10)
            line.addWidget(sw)
            line.addStretch(1)
            self._ext_widgets[ext.name] = (sw, row)
            self._ext_rows[ext.name] = row
            form.addRow(name, row)

        self._save_ext_btn = primary(i18n.tr("ini.save_ext"))
        self._save_ext_btn.clicked.connect(self._on_save_extensions_clicked)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(16, 16, 16, 16)
        content_layout.setSpacing(12)
        content_layout.addWidget(self._ext_search)
        content_layout.addLayout(form)
        content_layout.addSpacing(8)
        content_layout.addWidget(self._save_ext_btn)
        content_layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(content)
        return scroll

    def _build_raw_tab(self) -> QWidget:
        self.text = QTextEdit()
        self.text.setFontFamily("Consolas")
        self.text.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        self.text.setPlaceholderText(i18n.tr("ini.raw_placeholder"))

        self._raw_search = _SearchBar(i18n.tr("ini.raw_search"), self._search_raw)

        self._save_raw_btn = primary(i18n.tr("ini.save_raw"))
        self._save_raw_btn.clicked.connect(self._on_save_raw_clicked)

        buttons = QHBoxLayout()
        buttons.addWidget(self._save_raw_btn)
        buttons.addStretch(1)

        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        layout.addWidget(self._raw_search)
        layout.addWidget(self.text, 1)
        layout.addLayout(buttons)
        return box

    def _filter_extensions(self, text: str, _nav=None) -> None:
        needle = text.strip().lower()
        shown = 0
        for name, row in self._ext_rows.items():
            match = not needle or needle in name.lower() or needle in (
                next(e.note for e in EXTENSIONS if e.name == name).lower()
            )
            row.setVisible(match)
            shown += 1 if match else 0
        self._ext_search.count.setText(i18n.tr("ini.ext_count", n=shown))

    def _search_raw(self, text: str, nav=None) -> None:
        needle = text.strip()
        doc = self.text.document()
        # 清掉旧高亮
        cursor = QTextCursor(doc)
        cursor.select(QTextCursor.SelectionType.Document)
        fmt = QTextCharFormat()
        fmt.setBackground(self.text.palette().base())
        cursor.mergeCharFormat(fmt)

        if not needle:
            self._raw_search.count.setText("")
            return

        # 收集全部命中
        hits = []
        move = QTextCursor(doc)
        while True:
            move = doc.find(needle, move)
            if move.isNull():
                break
            hits.append(QTextCursor(move))
        self._raw_search.count.setText(i18n.tr("ini.raw_hits", n=len(hits)))

        if not hits:
            return
        for h in hits:
            h.mergeCharFormat(_HIGHLIGHT)
        # 导航：默认跳第一个，nav=1 下一个，nav=-1 上一个
        cur = self.text.textCursor().position()
        if nav == -1:
            before = [h for h in hits if h.selectionStart() < cur]
            target = before[-1] if before else hits[-1]
        else:
            after = [h for h in hits if h.selectionStart() > cur]
            target = after[0] if after else hits[0]
        self.text.setTextCursor(target)
        self.text.ensureCursorVisible()

    # ---------- 刷新 ----------

    def refresh(self) -> None:
        current = self.version.currentText()
        installed = self.php.installed()
        self.version.blockSignals(True)
        self.version.clear()
        self.version.addItems(installed)
        target = current if current in installed else (self.php.active() or "")
        if target in installed:
            self.version.setCurrentIndex(installed.index(target))
        self.version.blockSignals(False)
        self._reload()

    def _reload(self) -> None:
        version = self.version.currentText()
        if not version:
            self.text.clear()
            return
        self.header.set_subtitle(i18n.tr("ini.subtitle_ver", version=version))
        try:
            text = self.editor.read(version)
        except Exception as exc:  # noqa: BLE001
            self.text.setPlainText(i18n.tr("ini.read_fail", err=exc))
            return
        self.text.setPlainText(text)

        for key, row in self._rows.items():
            value = IniEditor.parse_value(text, key) or ""
            row.box.blockSignals(True)
            row.box.setCurrentText(value)
            idx = row.box.findText(value)
            if idx < 0 and value:
                row.box.addItem(value)
                row.box.setCurrentIndex(row.box.count() - 1)
            row.box.blockSignals(False)

        for name, sw in self._ext_boxes.items():
            enabled = self.editor.extension_enabled(text, name)
            sw.blockSignals(True)
            sw.setChecked(enabled)
            sw.blockSignals(False)

    # ---------- 保存 ----------

    def _on_save_common_clicked(self) -> None:
        self.busy_sync(
            i18n.tr("busy.ini_save"),
            self.save_common,
            buttons=(self._save_common_btn,),
            overlay=False,
        )

    def _on_save_extensions_clicked(self) -> None:
        self.busy_sync(
            i18n.tr("busy.ini_save"),
            self.save_extensions,
            buttons=(self._save_ext_btn,),
            overlay=False,
        )

    def _on_save_raw_clicked(self) -> None:
        self.busy_sync(
            i18n.tr("busy.ini_save"),
            self.save_raw,
            buttons=(self._save_raw_btn,),
            overlay=False,
        )

    def save_common(self) -> None:
        version = self.version.currentText()
        if not version:
            return
        changed = {}
        for key, row in self._rows.items():
            new = row.box.currentText().strip()
            if not new:
                continue
            old = self.editor.get_value(version, key)
            if (old or "") != new:
                changed[key] = new
        if not changed:
            QMessageBox.information(self, i18n.tr("common.tip"), i18n.tr("common.no_changes"))
            return
        try:
            self.editor.set_values(version, changed)
        except Exception as exc:  # noqa: BLE001
            _err(self, i18n.tr("common.save_failed"), exc)
            return
        self._reload()
        QMessageBox.information(self, i18n.tr("common.saved"), i18n.tr("ini.msg.saved_common"))

    def save_extensions(self) -> None:
        version = self.version.currentText()
        if not version:
            return
        enabled_now = self.editor.enabled_extensions(version)
        toggled: list[tuple[str, bool]] = []
        for name, sw in self._ext_boxes.items():
            want = sw.isChecked()
            if want != (name in enabled_now):
                toggled.append((name, want))
        if not toggled:
            QMessageBox.information(self, i18n.tr("common.tip"), i18n.tr("common.no_changes"))
            return
        try:
            self.editor.set_extensions(version, dict(toggled))
        except Exception as exc:  # noqa: BLE001
            _err(self, i18n.tr("common.save_failed"), exc)
            return
        self._reload()
        on_s, off_s = i18n.tr("ini.on_short"), i18n.tr("ini.off_short")
        names = "、".join(f"{n}{on_s if w else off_s}" for n, w in toggled)
        QMessageBox.information(
            self, i18n.tr("common.saved"), i18n.tr("ini.msg.saved_ext", names=names)
        )

    def save_raw(self) -> None:
        version = self.version.currentText()
        if not version:
            return
        try:
            backup = self.editor.save(version, self.text.toPlainText())
        except Exception as exc:  # noqa: BLE001
            _err(self, i18n.tr("common.save_failed"), exc)
            return
        self._reload()
        QMessageBox.information(
            self, i18n.tr("common.saved"), i18n.tr("ini.msg.saved_raw", name=backup.name)
        )


def _err(parent, title: str, exc: Exception) -> None:
    QMessageBox.critical(parent, title, str(exc))
