"""日志页：查看 Nginx 与 PHP 日志，自动刷新，可清空/打开所在目录。"""

from __future__ import annotations

import subprocess

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core import i18n
from core.log_manager import LogFile, nginx_logs, php_log_hint, php_logs
from core.php_manager import PHPManager
from gui.ui import PageHeader, card_panel, danger


class LogPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.php = PHPManager()
        self._logs: list[LogFile] = []

        self.source = QComboBox()
        self.source.setMinimumWidth(260)
        self.source.currentIndexChanged.connect(lambda _i: self.load())
        self._reload_btn = QPushButton(i18n.tr("logs.rescan"))
        self._reload_btn.clicked.connect(self.rescan)

        self.follow = QCheckBox(i18n.tr("logs.auto_refresh"))
        self.follow.setChecked(True)
        self.interval = QSpinBox()
        self.interval.setRange(1, 60)
        self.interval.setValue(2)
        self.interval.setSuffix(i18n.tr("logs.sec_suffix"))
        self.interval.valueChanged.connect(self._restart_timer)
        self.follow.toggled.connect(self._restart_timer)

        self._open_btn = QPushButton(i18n.tr("logs.open_dir"))
        self._open_btn.clicked.connect(self.open_dir)
        self._clear_btn = danger(i18n.tr("logs.clear_log"), i18n.tr("logs.clear_log_tip"))
        self._clear_btn.clicked.connect(self.clear_log)
        self._copy_btn = QPushButton(i18n.tr("logs.copy_all"))
        self._copy_btn.clicked.connect(self.copy_all)

        self.hint = QLabel("")
        self.hint.setStyleSheet("color: #b58900; background: transparent; border: none;")
        self.hint.setWordWrap(True)
        self.hint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.text = QTextEdit()
        self.text.setReadOnly(True)
        self.text.setFontFamily("Consolas")
        self.text.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        self.count_label = QLabel("")
        self.count_label.setStyleSheet("color: #888; background: transparent; border: none;")

        # 关键词过滤（设计稿工具行的「过滤关键词…」）
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText(i18n.tr("logs.filter_placeholder"))
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(lambda _t: self.load())

        self._export_btn = QPushButton(i18n.tr("logs.export_log"))
        self._export_btn.clicked.connect(self.export_log)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(self.source, 1)
        top.addWidget(self.filter_edit, 1)
        top.addWidget(self._export_btn)

        self._interval_lbl = QLabel(i18n.tr("logs.interval"))
        controls = QHBoxLayout()
        controls.setSpacing(8)
        controls.addWidget(self.follow)
        controls.addWidget(self._interval_lbl)
        controls.addWidget(self.interval)
        controls.addStretch(1)
        for b in (self._open_btn, self._clear_btn, self._copy_btn):
            controls.addWidget(b)

        terminal_card = card_panel()
        terminal_layout = QVBoxLayout(terminal_card)
        terminal_layout.setContentsMargins(12, 12, 12, 12)
        terminal_layout.setSpacing(8)
        terminal_layout.addLayout(top)
        terminal_layout.addWidget(self.text, 1)
        bottom_row = QHBoxLayout()
        bottom_row.addWidget(self.count_label)
        bottom_row.addStretch(1)
        bottom_row.addWidget(self.hint)
        terminal_layout.addLayout(bottom_row)

        self.header = PageHeader(i18n.tr("logs.title"), i18n.tr("logs.subtitle"))
        self.header.add_action(self._reload_btn)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        layout.addWidget(self.header)
        layout.addLayout(controls)
        layout.addWidget(terminal_card, 1)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.load)
        self._restart_timer()
        self.rescan()

    def retranslate(self) -> None:
        self.header.title.setText(i18n.tr("logs.title"))
        self.header.set_subtitle(i18n.tr("logs.subtitle"))
        self._reload_btn.setText(i18n.tr("logs.rescan"))
        self.follow.setText(i18n.tr("logs.auto_refresh"))
        self._interval_lbl.setText(i18n.tr("logs.interval"))
        self.interval.setSuffix(i18n.tr("logs.sec_suffix"))
        self._open_btn.setText(i18n.tr("logs.open_dir"))
        self._clear_btn.setText(i18n.tr("logs.clear_log"))
        self._clear_btn.setToolTip(i18n.tr("logs.clear_log_tip"))
        self._copy_btn.setText(i18n.tr("logs.copy_all"))
        self.filter_edit.setPlaceholderText(i18n.tr("logs.filter_placeholder"))
        self._export_btn.setText(i18n.tr("logs.export_log"))
        if not self._logs:
            self.text.setPlainText(i18n.tr("logs.empty_msg"))
        else:
            self.load()

    # ---------- 扫描 ----------

    def rescan(self) -> None:
        self.source.blockSignals(True)
        self.source.clear()
        self._logs = nginx_logs()
        for log in self._logs:
            self.source.addItem(f"[Nginx] {log.label}", log.path)
        active = self.php.active()
        if active:
            for log in php_logs(active):
                self._logs.append(log)
                self.source.addItem(f"[PHP {active}] {log.label}", log.path)
        self.source.blockSignals(False)
        if not self._logs:
            self.text.setPlainText(i18n.tr("logs.empty_msg"))
            return
        # 保持当前选择
        current = self.source.currentData()
        idx = 0
        for log in self._logs:
            if log.path == current:
                idx = self._logs.index(log)
                break
        self.source.setCurrentIndex(idx)
        self.load()

    def _current(self) -> LogFile | None:
        idx = self.source.currentIndex()
        return self._logs[idx] if 0 <= idx < len(self._logs) else None

    # ---------- 显示 ----------

    def load(self) -> None:
        log = self._current()
        if log is None:
            return
        self._render_colored(log.read())
        # 跟随滚动到底部（仅当用户本来就在底部附近）
        sb = self.text.verticalScrollBar()
        at_bottom = sb.value() >= sb.maximum() - 40
        if at_bottom:
            sb.setValue(sb.maximum())
        hint = php_log_hint(self.php.active()) if log.label.startswith("PHP") else ""
        self.hint.setText(hint or "")
        lines = [ln for ln in self.text.toPlainText().splitlines() if ln.strip()]
        self.count_label.setText(i18n.tr("logs.count_fmt", label=log.label, n=len(lines)))

    def _render_colored(self, raw: str) -> None:
        """按行着色渲染：错误红、警告黄，其余用默认文字色（设计稿日志页样式）。"""
        import html
        import re

        from PyQt6.QtGui import QPalette

        default = self.text.palette().color(QPalette.ColorRole.Text).name()
        error_color = "#e06c6c"
        warn_color = "#e5b567"
        error_re = re.compile(r"\b(error|critical|emerg|fail)|错误|失败", re.IGNORECASE)
        warn_re = re.compile(r"\b(warn|deprecated)|警告", re.IGNORECASE)

        needle = ""
        if hasattr(self, "filter_edit"):
            needle = self.filter_edit.text().strip().lower()

        parts = []
        for line in raw.splitlines():
            if needle and needle not in line.lower():
                continue
            escaped = html.escape(line, quote=False)
            if error_re.search(line):
                color = error_color
            elif warn_re.search(line):
                color = warn_color
            else:
                color = default
            parts.append(f'<span style="color:{color};">{escaped}</span>')
        self.text.setHtml("<br>".join(parts) or "&nbsp;")

    def export_log(self) -> None:
        """把当前日志内容另存为文本文件。"""
        log = self._current()
        if log is None:
            return
        from PyQt6.QtWidgets import QFileDialog

        path, _ = QFileDialog.getSaveFileName(
            self, i18n.tr("logs.export_log"), log.path.name, i18n.tr("nginx.log_filter")
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(log.read())
        except OSError as exc:
            QMessageBox.critical(self, i18n.tr("common.export_failed"), str(exc))
            return
        self.hint.setText(i18n.tr("logs.exported", path=path))

    def _restart_timer(self) -> None:
        if self.follow.isChecked():
            self.timer.start(self.interval.value() * 1000)
        else:
            self.timer.stop()

    def showEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        super().showEvent(event)
        if self.follow.isChecked():
            self.timer.start(self.interval.value() * 1000)

    def hideEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        super().hideEvent(event)
        self.timer.stop()

    # ---------- 操作 ----------

    def open_dir(self) -> None:
        log = self._current()
        if log is None:
            return
        log.path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["explorer", "/select,", str(log.path)])

    def clear_log(self) -> None:
        log = self._current()
        if log is None:
            return
        if not log.exists():
            return
        if (
            QMessageBox.question(
                self, i18n.tr("common.clear"), i18n.tr("logs.clear_confirm", name=log.path.name)
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        try:
            with log.path.open("wb"):
                pass
        except OSError as exc:
            QMessageBox.critical(self, i18n.tr("common.clear_failed"), str(exc))
            return
        self.load()

    def copy_all(self) -> None:
        log = self._current()
        if log is None:
            return
        text = log.read()
        QApplication.clipboard().setText(text)
        self.hint.setText(i18n.tr("logs.copied", n=len(text)))
