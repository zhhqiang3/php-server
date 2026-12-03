"""导入配置弹窗：预览差异、选择冲突策略、自动下载缺失版本并还原配置。"""

from __future__ import annotations

import json
from pathlib import Path

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

from core import backup_manager
from gui.ui import primary
from gui.widgets import DownloadBar, DownloadTask


class _ImportTask(DownloadTask):
    """在后台执行 import_backup，额外转发步骤提示信号。"""

    step = pyqtSignal(str)

    def __init__(
        self,
        zip_path: Path,
        overwrite: bool,
        restore_hosts: bool,
        parent=None,
    ) -> None:
        self._zip_path = zip_path
        self._overwrite = overwrite
        self._restore_hosts = restore_hosts
        self.report: dict | None = None
        super().__init__(self._run_import, parent=parent)

    def _run_import(self, progress=None, cancel=None) -> str:
        self.report = backup_manager.import_backup(
            self._zip_path,
            overwrite=self._overwrite,
            restore_hosts=self._restore_hosts,
            progress=progress,
            cancel=cancel,
            on_step=self.step.emit,
        )
        return json.dumps(self.report, ensure_ascii=False)


class ImportDialog(QDialog):
    """预览配置包并执行导入（含自动下载 PHP / Nginx）。"""

    def __init__(self, zip_path: Path, parent=None) -> None:
        super().__init__(parent)
        self.zip_path = Path(zip_path)
        self.preview = backup_manager.inspect_backup(self.zip_path)
        self.report: dict | None = None
        self._task: _ImportTask | None = None

        self.setWindowTitle("导入配置")

        self.summary = QTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setMinimumHeight(210)
        self.summary.setPlainText(self._format_preview(self.preview))

        self.overwrite_check = QCheckBox(
            "覆盖同名站点与已装 PHP 的 php.ini（覆盖前自动备份）"
        )
        self.overwrite_check.setChecked(False)

        hosts_count = len(self.preview.get("hosts") or [])
        self.hosts_check = QCheckBox(f"同步恢复 Hosts 本地域名记录（{hosts_count} 条）")
        self.hosts_check.setChecked(hosts_count > 0)
        self.hosts_check.setEnabled(hosts_count > 0)

        self.status_lbl = QLabel("请确认以上导入内容；缺失的 PHP / Nginx 版本将自动下载。")
        self.status_lbl.setStyleSheet("color: #8b8b8b; background: transparent; border: none;")
        self.status_lbl.setWordWrap(True)

        self.download = DownloadBar()

        self.start_btn = primary("开始导入")
        self.start_btn.setDefault(True)
        self.cancel_btn = QPushButton("取消")
        buttons = QDialogButtonBox()
        buttons.addButton(self.start_btn, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(self.cancel_btn, QDialogButtonBox.ButtonRole.RejectRole)
        self.start_btn.clicked.connect(self._start)
        self.cancel_btn.clicked.connect(self._cancel_or_close)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        layout.addWidget(self.summary, 1)
        layout.addWidget(self.overwrite_check)
        layout.addWidget(self.hosts_check)
        layout.addWidget(self.status_lbl)
        layout.addWidget(self.download)
        layout.addWidget(buttons)
        self.resize(560, 440)

    @staticmethod
    def _format_preview(preview: dict) -> str:
        lines = [
            f"配置包：{Path(preview['path']).name}",
            f"导出时间：{preview.get('exported_at') or '未知'}",
            "",
        ]
        nginx = preview.get("nginx") or {}
        if nginx.get("needed"):
            ver = nginx.get("version") or "最新稳定版"
            if nginx.get("installed_locally"):
                local_v = nginx.get("local_version") or "未知"
                lines.append(f"Nginx：{ver}（本地已安装 {local_v}）")
            else:
                lines.append(f"Nginx：{ver}（本地未安装，将自动下载；不可用时改用最新稳定版）")
        else:
            lines.append("Nginx：导出包未包含 Nginx")

        php_rows = preview.get("php") or []
        if php_rows:
            lines.append("PHP 版本：")
            for row in php_rows:
                state = "本地已安装" if row["installed_locally"] else "将自动下载"
                ini_tag = "含 php.ini" if row["has_profile"] else "无 php.ini"
                lines.append(f"  - {row['version']}（{state}，{ini_tag}）")
        else:
            lines.append("PHP 版本：无")

        site_rows = preview.get("sites") or []
        if site_rows:
            lines.append("站点：")
            for s in site_rows:
                tags = []
                if s["conflict_name"]:
                    tags.append("同名冲突：默认跳过")
                if s["conflict_endpoint"]:
                    tags.append(f"端口域名被 {s['conflict_endpoint']} 占用")
                note = f" [{'，'.join(tags)}]" if tags else ""
                lines.append(
                    f"  - {s['name']}  http://{s['host']}:{s['port']}  "
                    f"PHP {s['php'] or '默认'} -> {s['resolved_root']}{note}"
                )
        else:
            lines.append("站点：无")

        hosts_rows = preview.get("hosts") or []
        lines.append(f"Hosts 记录：{len(hosts_rows)} 条")
        return "\n".join(lines)

    def _start(self) -> None:
        self.start_btn.setEnabled(False)
        self.overwrite_check.setEnabled(False)
        self.hosts_check.setEnabled(False)
        self.status_lbl.setText("准备导入…")

        task = _ImportTask(
            self.zip_path,
            overwrite=self.overwrite_check.isChecked(),
            restore_hosts=self.hosts_check.isChecked(),
            parent=self,
        )
        self._task = task
        task.step.connect(self.status_lbl.setText)
        task.done.connect(self._on_done)
        task.failed.connect(self._on_failed)
        self.download.start(task)

    def _cancel_or_close(self) -> None:
        if self._task and self._task.isRunning():
            self._task.cancel()
            self.status_lbl.setText("正在取消…")
            return
        self.reject()

    def _on_done(self, _raw: str) -> None:
        self.report = self._task.report if self._task else {}
        rep = self.report or {}
        lines = []
        if rep.get("nginx_installed"):
            lines.append(f"Nginx 已安装：{rep['nginx_installed']}")
        if rep.get("php_installed"):
            lines.append(f"PHP 已下载安装：{', '.join(rep['php_installed'])}")
        if rep.get("fallbacks"):
            lines.append(f"已回退到最新稳定版：{', '.join(rep['fallbacks'])}")
        if rep.get("sites_imported"):
            lines.append(f"已导入站点：{', '.join(rep['sites_imported'])}")
        if rep.get("sites_skipped"):
            lines.append(f"已跳过同名站点：{', '.join(rep['sites_skipped'])}")
        if rep.get("warnings"):
            lines.append("提示：\n" + "\n".join(f"- {w}" for w in rep["warnings"]))
        QMessageBox.information(self, "导入完成", "\n".join(lines) or "配置已导入")
        self.accept()

    def _on_failed(self, msg: str) -> None:
        self.download.reset()
        self.start_btn.setEnabled(True)
        self.overwrite_check.setEnabled(True)
        self.hosts_check.setEnabled(len(self.preview.get("hosts") or []) > 0)
        self.status_lbl.setText(f"导入失败：{msg}")
        QMessageBox.warning(self, "导入失败", msg)
