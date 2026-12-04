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

from core import backup_manager, i18n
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

        self.setWindowTitle(i18n.tr("import.title"))

        self.summary = QTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setMinimumHeight(210)
        self.summary.setPlainText(self._format_preview(self.preview))

        self.overwrite_check = QCheckBox(i18n.tr("import.overwrite"))
        self.overwrite_check.setChecked(False)

        hosts_count = len(self.preview.get("hosts") or [])
        self.hosts_check = QCheckBox(i18n.tr("import.hosts_check", n=hosts_count))
        self.hosts_check.setChecked(hosts_count > 0)
        self.hosts_check.setEnabled(hosts_count > 0)

        self.status_lbl = QLabel(i18n.tr("import.confirm_hint"))
        self.status_lbl.setStyleSheet("color: #8b8b8b; background: transparent; border: none;")
        self.status_lbl.setWordWrap(True)

        self.download = DownloadBar()

        self.start_btn = primary(i18n.tr("import.start"))
        self.start_btn.setDefault(True)
        self.cancel_btn = QPushButton(i18n.tr("common.cancel"))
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
            i18n.tr("import.preview.pkg", name=Path(preview["path"]).name),
            i18n.tr("import.preview.time", time=preview.get("exported_at") or i18n.tr("common.unknown")),
            "",
        ]
        nginx = preview.get("nginx") or {}
        if nginx.get("needed"):
            ver = nginx.get("version") or i18n.tr("import.preview.latest_stable")
            if nginx.get("installed_locally"):
                local_v = nginx.get("local_version") or i18n.tr("common.unknown")
                lines.append(i18n.tr("import.preview.nginx_local", ver=ver, local=local_v))
            else:
                lines.append(i18n.tr("import.preview.nginx_dl", ver=ver))
        else:
            lines.append(i18n.tr("import.preview.nginx_none"))

        php_rows = preview.get("php") or []
        if php_rows:
            lines.append(i18n.tr("import.preview.php_head"))
            for row in php_rows:
                state = i18n.tr(
                    "import.preview.local" if row["installed_locally"] else "import.preview.auto_dl"
                )
                ini_tag = i18n.tr(
                    "import.preview.has_ini" if row["has_profile"] else "import.preview.no_ini"
                )
                lines.append(f"  - {row['version']} ({state}, {ini_tag})")
        else:
            lines.append(i18n.tr("import.preview.php_none"))

        site_rows = preview.get("sites") or []
        if site_rows:
            lines.append(i18n.tr("import.preview.sites_head"))
            for s in site_rows:
                tags = []
                if s["conflict_name"]:
                    tags.append(i18n.tr("import.preview.conflict_name"))
                if s["conflict_endpoint"]:
                    tags.append(i18n.tr("import.preview.conflict_ep", name=s["conflict_endpoint"]))
                note = f" [{', '.join(tags)}]" if tags else ""
                lines.append(
                    f"  - {s['name']}  http://{s['host']}:{s['port']}  "
                    f"PHP {s['php'] or i18n.tr('import.preview.default')} -> {s['resolved_root']}{note}"
                )
        else:
            lines.append(i18n.tr("import.preview.sites_none"))

        hosts_rows = preview.get("hosts") or []
        lines.append(i18n.tr("import.preview.hosts", n=len(hosts_rows)))
        return "\n".join(lines)

    def _start(self) -> None:
        self.start_btn.setEnabled(False)
        self.overwrite_check.setEnabled(False)
        self.hosts_check.setEnabled(False)
        self.status_lbl.setText(i18n.tr("import.preparing"))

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
            self.status_lbl.setText(i18n.tr("import.cancelling"))
            return
        self.reject()

    def closeEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        if self._task and self._task.isRunning():
            self._task.cancel()
            self.status_lbl.setText(i18n.tr("import.cancelling_wait"))
            event.ignore()
            return
        super().closeEvent(event)

    def _on_done(self, _raw: str) -> None:
        self.report = self._task.report if self._task else {}
        rep = self.report or {}
        lines = []
        if rep.get("nginx_installed"):
            lines.append(i18n.tr("import.report.nginx", ver=rep["nginx_installed"]))
        if rep.get("php_installed"):
            lines.append(i18n.tr("import.report.php", vers=", ".join(rep["php_installed"])))
        if rep.get("fallbacks"):
            lines.append(i18n.tr("import.report.fallback", vers=", ".join(rep["fallbacks"])))
        if rep.get("sites_imported"):
            lines.append(i18n.tr("import.report.sites", names=", ".join(rep["sites_imported"])))
        if rep.get("sites_skipped"):
            lines.append(i18n.tr("import.report.skipped", names=", ".join(rep["sites_skipped"])))
        if rep.get("warnings"):
            items = "\n".join(f"- {w}" for w in rep["warnings"])
            lines.append(i18n.tr("import.report.warnings", items=items))
        QMessageBox.information(
            self, i18n.tr("import.done_title"), "\n".join(lines) or i18n.tr("import.done_default")
        )
        self.accept()

    def _on_failed(self, msg: str) -> None:
        self.download.reset()
        self.start_btn.setEnabled(True)
        self.overwrite_check.setEnabled(True)
        self.hosts_check.setEnabled(len(self.preview.get("hosts") or []) > 0)
        self.status_lbl.setText(i18n.tr("import.fail_status", err=msg))
        QMessageBox.warning(self, i18n.tr("import.fail_title"), msg)
