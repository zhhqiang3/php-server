"""版本更新弹窗：展示新版说明、支持指定安装目录并执行下载与安装。"""

from __future__ import annotations

import webbrowser
from pathlib import Path

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

from core import events, i18n, paths, updater
from core.updater import InstallResult, ReleaseInfo
from core.version import APP_VERSION
from gui.ui import primary
from gui.widgets import DownloadBar, DownloadTask


def _format_size(num_bytes: int) -> str:
    if num_bytes <= 0:
        return i18n.tr("common.unknown")
    mb = num_bytes / (1024 * 1024)
    if mb >= 1:
        return f"{mb:.1f} MB"
    return f"{max(1, num_bytes // 1024)} KB"


class _UpdateInstallTask(DownloadTask):
    """在后台下载（若尚未缓存）并安装更新到指定目录。"""

    step = pyqtSignal(str)

    def __init__(
        self,
        release: ReleaseInfo,
        install_dir: Path,
        *,
        copy_config: bool,
        relaunch: bool,
        launch_detached: bool,
        parent=None,
    ) -> None:
        self._release = release
        self._install_dir = install_dir
        self._copy_config = copy_config
        self._relaunch = relaunch
        self._launch_detached = launch_detached
        self.install_result: InstallResult | None = None
        super().__init__(self._run, parent=parent)

    def _run(self, progress=None, cancel=None) -> str:
        cached = updater.cached_download_path(self._release)
        if cached is None:
            self.step.emit(
                i18n.tr(
                    "update.dialog.status_downloading",
                    name=self._release.asset_name or updater.DEFAULT_EXE_NAME,
                )
            )
            pkg_path = updater.download_update(self._release, progress=progress, cancel=cancel)
        else:
            pkg_path = cached
            if progress:
                size = pkg_path.stat().st_size
                progress(size, size, 0.0, 0.0)

        self.step.emit(i18n.tr("update.dialog.status_installing", dir=str(self._install_dir)))
        self.install_result = updater.install_update(
            pkg_path,
            self._install_dir,
            copy_config=self._copy_config,
            relaunch=self._relaunch,
            launch_detached=self._launch_detached,
            version=self._release.version,
        )
        return str(self.install_result.target_dir)


class UpdateDialog(QDialog):
    """展示发现的新版本，支持修改安装目录、下载更新包并立即安装。"""

    def __init__(
        self,
        release: ReleaseInfo,
        parent=None,
        *,
        launch_detached: bool = True,
    ) -> None:
        super().__init__(parent)
        self.release = release
        self._launch_detached = launch_detached
        self._task: _UpdateInstallTask | None = None
        self.install_result: InstallResult | None = None
        self.needs_app_quit = False
        self.skipped = False

        self.setWindowTitle(i18n.tr("update.dialog.title"))
        self.resize(560, 440)

        self.version_lbl = QLabel(
            i18n.tr(
                "update.dialog.version_line",
                current=APP_VERSION,
                remote=release.version,
            )
        )
        self.version_lbl.setProperty("role", "strong")

        cached = updater.cached_download_path(release)
        if release.asset_url:
            asset_text = i18n.tr(
                "update.dialog.asset_line",
                name=release.asset_name or updater.DEFAULT_EXE_NAME,
                size=_format_size(release.asset_size),
            )
            if cached is not None:
                asset_text = f"{asset_text} {i18n.tr('update.dialog.cached')}"
        else:
            asset_text = i18n.tr("update.dialog.asset_none")
        self.asset_lbl = QLabel(asset_text)
        self.asset_lbl.setProperty("role", "muted")
        self.asset_lbl.setWordWrap(True)

        self.notes_lbl = QLabel(i18n.tr("update.dialog.notes_label"))
        self.notes_lbl.setProperty("role", "strong")

        self.notes_edit = QTextEdit()
        self.notes_edit.setReadOnly(True)
        self.notes_edit.setMinimumHeight(140)
        self.notes_edit.setPlainText(release.notes or i18n.tr("update.dialog.notes_empty"))

        dir_row = QHBoxLayout()
        dir_row.setContentsMargins(0, 0, 0, 0)
        dir_row.setSpacing(6)
        self.dir_lbl = QLabel(i18n.tr("update.dialog.dir_label"))
        self.dir_edit = QLineEdit(str(updater.effective_install_dir()))
        self.dir_edit.textChanged.connect(self._on_dir_changed)
        self.browse_dir_btn = QPushButton(i18n.tr("update.dialog.dir_browse"))
        self.browse_dir_btn.clicked.connect(self._browse_dir)
        self.default_dir_btn = QPushButton(i18n.tr("update.dialog.dir_default"))
        self.default_dir_btn.clicked.connect(self._reset_dir)
        dir_row.addWidget(self.dir_lbl)
        dir_row.addWidget(self.dir_edit, 1)
        dir_row.addWidget(self.browse_dir_btn)
        dir_row.addWidget(self.default_dir_btn)

        self.copy_config_check = QCheckBox(i18n.tr("update.dialog.copy_config"))
        self.relaunch_check = QCheckBox(i18n.tr("update.dialog.relaunch"))
        self.relaunch_check.setChecked(True)

        self.status_lbl = QLabel("")
        self.status_lbl.setProperty("role", "muted")
        self.status_lbl.setWordWrap(True)

        self.download = DownloadBar()

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(8)
        self.skip_btn = QPushButton(i18n.tr("update.dialog.skip_version"))
        self.skip_btn.clicked.connect(self._skip_version)
        self.release_btn = QPushButton(i18n.tr("update.dialog.open_release"))
        self.release_btn.clicked.connect(self._open_release_page)
        self.close_btn = QPushButton(i18n.tr("update.dialog.later"))
        self.close_btn.clicked.connect(self.reject)
        install_label = (
            i18n.tr("update.dialog.install_now")
            if cached is not None
            else i18n.tr("update.dialog.download_install")
        )
        self.install_btn = primary(install_label)
        self.install_btn.setEnabled(bool(release.asset_url))
        self.install_btn.setDefault(True)
        self.install_btn.clicked.connect(self._start_install)
        btn_row.addWidget(self.skip_btn)
        btn_row.addWidget(self.release_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(self.close_btn)
        btn_row.addWidget(self.install_btn)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        layout.addWidget(self.version_lbl)
        layout.addWidget(self.asset_lbl)
        layout.addWidget(self.notes_lbl)
        layout.addWidget(self.notes_edit, 1)
        layout.addLayout(dir_row)
        layout.addWidget(self.copy_config_check)
        layout.addWidget(self.relaunch_check)
        layout.addWidget(self.status_lbl)
        layout.addWidget(self.download)
        layout.addLayout(btn_row)

        self._on_dir_changed(self.dir_edit.text())

    def _target_dir(self) -> Path:
        raw = self.dir_edit.text().strip()
        return updater.effective_install_dir(raw or None)

    def _is_custom_dir(self, target: Path) -> bool:
        try:
            return target.resolve() != paths.ROOT.resolve()
        except OSError:
            return str(target) != str(paths.ROOT)

    def _on_dir_changed(self, _text: str) -> None:
        target = self._target_dir()
        custom = self._is_custom_dir(target)
        self.copy_config_check.setVisible(custom)
        self.copy_config_check.setEnabled(custom)
        if custom:
            self.copy_config_check.setChecked(not (target / "config" / "config.yaml").exists())
        else:
            self.copy_config_check.setChecked(False)

    def _browse_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            i18n.tr("settings.update.dir_dialog"),
            str(self._target_dir()),
        )
        if chosen:
            self.dir_edit.setText(chosen)

    def _reset_dir(self) -> None:
        self.dir_edit.setText(str(paths.ROOT))

    def _open_release_page(self) -> None:
        if self.release.html_url:
            webbrowser.open(self.release.html_url)

    def _skip_version(self) -> None:
        updater.save_update_settings(skipped_version=self.release.version)
        self.skipped = True
        self.reject()

    def _set_busy(self, busy: bool) -> None:
        self.dir_edit.setEnabled(not busy)
        self.browse_dir_btn.setEnabled(not busy)
        self.default_dir_btn.setEnabled(not busy)
        self.copy_config_check.setEnabled(not busy and self._is_custom_dir(self._target_dir()))
        self.relaunch_check.setEnabled(not busy)
        self.install_btn.setEnabled(not busy and bool(self.release.asset_url))
        self.skip_btn.setEnabled(not busy)

    def _start_install(self) -> None:
        if self._task is not None and self._task.isRunning():
            return
        target = self._target_dir()
        # 多实例预检：MCP 客户端拉起的 --mcp-http 进程也会占用 exe，
        # 不提示的话替换脚本要干等 5 分钟才放弃，用户完全无感知。
        others = updater.running_instances_of(target / updater.DEFAULT_EXE_NAME)
        if others:
            pids = ", ".join(str(i["pid"]) for i in others)
            events.publish(
                "WARN",
                "updater",
                f"检测到 {len(others)} 个其它实例占用 exe（PID: {pids}），已取消本次安装",
            )
            QMessageBox.warning(
                self,
                i18n.tr("update.dialog.fail_title"),
                i18n.tr("update.dialog.instances_running", n=len(others), pids=pids),
            )
            return
        # 记住本次用户选择的安装目录（恢复当前目录则记为空串，跟随 exe 位置）
        saved_dir = str(target) if self._is_custom_dir(target) else ""
        updater.save_update_settings(install_dir=saved_dir, skipped_version="")

        self._set_busy(True)
        task = _UpdateInstallTask(
            self.release,
            target,
            copy_config=self.copy_config_check.isChecked(),
            relaunch=self.relaunch_check.isChecked(),
            launch_detached=self._launch_detached,
            parent=self,
        )
        self._task = task
        task.step.connect(self.status_lbl.setText)
        task.done.connect(self._on_done)
        task.failed.connect(self._on_failed)
        self.download.start(task)

    def _on_done(self, _summary: str) -> None:
        task = self._task
        self._task = None
        self._set_busy(False)
        result = task.install_result if task is not None else None
        self.install_result = result
        if result is None:
            self.accept()
            return

        # self_replace 只是把新版准备好，真正替换发生在退出后，不能提前报「已安装」
        mode_text = "已就绪，退出程序后自动替换" if result.mode == "self_replace" else "已安装"
        events.publish(
            "SUCCESS",
            "updater",
            f"v{self.release.version} {mode_text} → {result.target_dir}",
        )
        if result.needs_restart:
            self.needs_app_quit = True
            QMessageBox.information(
                self,
                i18n.tr("update.dialog.done_title"),
                i18n.tr("update.dialog.done_self", dir=str(result.target_dir)),
            )
            self.accept()
            return

        msg = i18n.tr("update.dialog.done_direct", dir=str(result.target_dir))
        if result.copied_config_files > 0:
            msg += i18n.tr("update.dialog.done_copied", n=result.copied_config_files)
        QMessageBox.information(self, i18n.tr("update.dialog.done_title"), msg)
        self.accept()

    def _on_failed(self, msg: str) -> None:
        self._task = None
        self._set_busy(False)
        self.download.reset(i18n.tr("common.failed"))
        self.status_lbl.setText(msg)
        QMessageBox.warning(self, i18n.tr("update.dialog.fail_title"), msg)

    def reject(self) -> None:  # noqa: N802 — Qt 命名
        if self._task is not None and self._task.isRunning():
            self._task.cancel()
            self._task.wait(3000)
        super().reject()
