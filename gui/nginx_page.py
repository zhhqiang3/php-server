"""Nginx 页：安装引导 / 运行管理 / vHost 监听表 / 实时事件流。

对齐 Stitch 导出的 nginx_php_nginx 稿：页头操作组、状态信息格（内核版本、主进程
PID、安装目录、运行时长、内存）、vHosts 表带行内快捷动作，以及带 STREAMING 的
「最近事件」。稿面的 74% 负载环图、14/1024 连接数等没有可靠数据源，改为真实
采集的进程信息 + 站点监听数，取不到显示 —，不编造数字。
"""

from __future__ import annotations

import webbrowser
from html import escape

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core import events, i18n, system_metrics
from core.nginx_manager import NginxManager
from gui.busy import BusyPageMixin
from gui.ui import (
    PageHeader,
    badge,
    card_panel,
    danger,
    dot,
    ghost,
    primary,
    restyle,
    section_title,
)
from gui.widgets import DownloadBar, DownloadTask

LEVEL_COLORS = {
    "INFO": None,           # 继承控件文字色，深浅主题都可读
    "DEBUG": "#8b8b8b",
    "SYSTEM": "#3f92d9",
    "SUCCESS": "#2ecc71",
    "WARN": "#e5b567",
    "ERROR": "#e06c6c",
}


class NginxPage(BusyPageMixin, QWidget):
    # vHost 行「配置」按钮：请求主窗口跳到站点页并选中该站点
    goto_site = pyqtSignal(str)
    # 跨线程安全投递事件（如后台导入线程 publish 的事件）
    _event_received = pyqtSignal(dict)

    def __init__(self) -> None:
        super().__init__()
        self.mgr = NginxManager()
        self._vhost_widgets: list[tuple[int, int, QWidget]] = []

        # --- 安装区（未安装时显示） ---
        self.install_widget = card_panel()
        self.version_box = QComboBox()
        self.version_box.setMinimumWidth(160)
        self.load_versions_btn = QPushButton(i18n.tr("nginx.load_versions"))
        self.load_versions_btn.clicked.connect(self._on_load_versions_clicked)
        self._install_btn = primary(i18n.tr("nginx.download_install"))
        self._install_btn.clicked.connect(self.install)

        install_inner = QVBoxLayout(self.install_widget)
        install_inner.setContentsMargins(12, 12, 12, 12)
        install_inner.setSpacing(10)
        self._install_title = QLabel(i18n.tr("nginx.install_title"))
        self._install_title.setStyleSheet("font-weight: 600; background: transparent; border: none;")
        self._install_note = QLabel(i18n.tr("nginx.install_note"))
        self._install_note.setStyleSheet("color: #888; background: transparent; border: none;")
        self._official_ver_lbl = QLabel(i18n.tr("nginx.official_version"))
        install_form = QHBoxLayout()
        install_form.setContentsMargins(0, 0, 0, 0)
        install_form.setSpacing(8)
        install_form.addWidget(self._official_ver_lbl)
        install_form.addWidget(self.version_box, 1)
        install_form.addWidget(self.load_versions_btn)
        install_form.addWidget(self._install_btn)
        install_inner.addWidget(self._install_title)
        install_inner.addWidget(self._install_note)
        install_inner.addLayout(install_form)

        # --- 管理区（已安装时显示） ---
        self.manage_widget = QWidget()
        self.state = QLabel()
        self.state.setStyleSheet(
            "font-size: 13pt; font-weight: 600; background: transparent; border: none;"
        )
        self.state_dot = dot("gray", i18n.tr("status.nginx_tip"))
        self.state_badge = badge(i18n.tr("common.not_running"), "gray")
        self.path_label = QLabel(str(self.mgr.prefix))
        self.path_label.setStyleSheet("background: transparent; border: none;")

        self.toggle_btn = primary(i18n.tr("common.start"))
        self.toggle_btn.clicked.connect(self._on_toggle_run_clicked)
        self._reload_btn = QPushButton(i18n.tr("common.reload"))
        self._reload_btn.clicked.connect(self._on_reload_clicked)
        self._test_btn = QPushButton(i18n.tr("nginx.test_conf"))
        self._test_btn.clicked.connect(self._on_test_config_clicked)
        self.uninstall_btn = danger(i18n.tr("nginx.uninstall"), i18n.tr("nginx.uninstall_tip"))
        self.uninstall_btn.clicked.connect(self._on_uninstall_clicked)

        state_row = QHBoxLayout()
        state_row.setSpacing(10)
        state_row.addWidget(self.state_dot)
        state_row.addWidget(self.state)
        state_row.addWidget(self.state_badge)
        state_row.addStretch(1)

        # 稿面信息格：键在上、值在下；全部来自真实进程/配置
        self.info_labels: dict[str, QLabel] = {}
        self._info_captions: dict[str, QLabel] = {}
        info_grid = QGridLayout()
        info_grid.setContentsMargins(0, 4, 0, 4)
        info_grid.setHorizontalSpacing(18)
        info_grid.setVerticalSpacing(6)
        info_keys = [
            ("内核版本", "nginx.info.arch"),
            ("主进程 PID", "nginx.info.pid"),
            ("安装根目录", "nginx.info.prefix"),
            ("主配置文件", "nginx.info.conf"),
            ("已运行", "nginx.info.uptime"),
            ("内存占用", "nginx.info.memory"),
            ("站点监听", "nginx.info.vhosts"),
        ]
        for col, (key, cap_key) in enumerate(info_keys):
            value = self.path_label if key == "安装根目录" else QLabel("—")
            if key != "安装根目录":
                value.setStyleSheet("background: transparent; border: none;")
            self.info_labels[key] = value
            cap_lbl = section_title(i18n.tr(cap_key))
            self._info_captions[cap_key] = cap_lbl
            box = QWidget()
            box_layout = QVBoxLayout(box)
            box_layout.setContentsMargins(0, 0, 0, 0)
            box_layout.setSpacing(2)
            box_layout.addWidget(cap_lbl)
            box_layout.addWidget(value)
            info_grid.addWidget(box, col // 4, col % 4, 1, 1)

        manage_layout = QVBoxLayout(self.manage_widget)
        manage_layout.setContentsMargins(0, 0, 0, 0)
        manage_layout.setSpacing(8)
        manage_layout.addLayout(state_row)
        manage_layout.addLayout(info_grid)

        status_card = card_panel()
        status_layout = QVBoxLayout(status_card)
        status_layout.setContentsMargins(14, 10, 14, 10)
        status_layout.setSpacing(8)
        status_layout.addWidget(self.manage_widget)

        # --- vHosts 表 ---
        self.vhost_table = QTableWidget(0, 5)
        self.vhost_table.setHorizontalHeaderLabels(
            [
                i18n.tr("nginx.col.server"),
                i18n.tr("nginx.col.listen"),
                i18n.tr("nginx.col.upstream"),
                i18n.tr("nginx.col.status"),
                i18n.tr("nginx.col.actions"),
            ]
        )
        self.vhost_table.verticalHeader().setVisible(False)
        self.vhost_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.vhost_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.vhost_table.setShowGrid(False)
        self.vhost_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.vhost_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.vhost_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.vhost_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.vhost_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.vhost_table.setColumnWidth(4, 160)
        self.vhost_table.setMaximumHeight(180)

        vhost_card = card_panel()
        vhost_layout = QVBoxLayout(vhost_card)
        vhost_layout.setContentsMargins(12, 10, 12, 10)
        vhost_layout.setSpacing(8)
        vhost_head = QHBoxLayout()
        vhost_head.setSpacing(8)
        self._vhost_sec_lbl = section_title(i18n.tr("nginx.vhosts_section"))
        vhost_head.addWidget(self._vhost_sec_lbl)
        self.vhost_badge = badge(i18n.tr("nginx.vhosts_badge", n=0), "gray")
        vhost_head.addWidget(self.vhost_badge)
        vhost_head.addStretch(1)
        vhost_layout.addLayout(vhost_head)
        vhost_layout.addWidget(self.vhost_table)
        self._vhost_hint = QLabel(i18n.tr("nginx.vhosts_hint"))
        self._vhost_hint.setStyleSheet("color: #8b8b8b; background: transparent; border: none;")
        vhost_layout.addWidget(self._vhost_hint)

        # --- 最近事件（结构化事件流，非磁盘日志文本） ---
        self.download = DownloadBar()
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setFontFamily("Consolas")
        self.log.setPlaceholderText(i18n.tr("nginx.events_placeholder"))

        self._clear_events_btn = ghost(i18n.tr("nginx.clear_console"))
        self._clear_events_btn.clicked.connect(self.clear_events)
        self._export_btn = ghost(i18n.tr("common.export"))
        self._export_btn.clicked.connect(self.export_events)
        events_card = card_panel()
        events_layout = QVBoxLayout(events_card)
        events_layout.setContentsMargins(12, 10, 12, 10)
        events_layout.setSpacing(8)
        events_head = QHBoxLayout()
        events_head.setSpacing(8)
        self._events_sec_lbl = section_title(i18n.tr("nginx.events_section"))
        events_head.addWidget(self._events_sec_lbl)
        events_head.addWidget(badge("STREAMING", "green"))
        events_head.addStretch(1)
        events_head.addWidget(self._clear_events_btn)
        events_head.addWidget(self._export_btn)
        events_layout.addLayout(events_head)
        events_layout.addWidget(self.log, 1)

        # --- 标题栏 ---
        self.header = PageHeader(i18n.tr("nginx.title"), i18n.tr("nginx.subtitle"))
        self.header.add_tag("vHosts / Reverse Proxy")
        self.header.add_actions([self._test_btn, self._reload_btn, self.toggle_btn, self.uninstall_btn])

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        layout.addWidget(self.header)
        layout.addWidget(self.install_widget)
        layout.addWidget(status_card)
        layout.addWidget(self.download)
        layout.addWidget(vhost_card, 1)
        layout.addWidget(events_card, 1)

        self._event_received.connect(self._render_event)
        events.subscribe(self._on_event)
        self.render_events()
        self.refresh()

    def retranslate(self) -> None:
        self.header.title.setText(i18n.tr("nginx.title"))
        self.load_versions_btn.setText(i18n.tr("nginx.load_versions"))
        self._install_btn.setText(i18n.tr("nginx.download_install"))
        self._install_title.setText(i18n.tr("nginx.install_title"))
        self._install_note.setText(i18n.tr("nginx.install_note"))
        self._official_ver_lbl.setText(i18n.tr("nginx.official_version"))
        self.state_dot.setToolTip(i18n.tr("status.nginx_tip"))
        self._reload_btn.setText(i18n.tr("common.reload"))
        self._test_btn.setText(i18n.tr("nginx.test_conf"))
        self.uninstall_btn.setText(i18n.tr("nginx.uninstall"))
        self.uninstall_btn.setToolTip(i18n.tr("nginx.uninstall_tip"))
        for cap_key, lbl in self._info_captions.items():
            lbl.setText(i18n.tr(cap_key))
        self.vhost_table.setHorizontalHeaderLabels(
            [
                i18n.tr("nginx.col.server"),
                i18n.tr("nginx.col.listen"),
                i18n.tr("nginx.col.upstream"),
                i18n.tr("nginx.col.status"),
                i18n.tr("nginx.col.actions"),
            ]
        )
        self._vhost_sec_lbl.setText(i18n.tr("nginx.vhosts_section"))
        self._vhost_hint.setText(i18n.tr("nginx.vhosts_hint"))
        self._events_sec_lbl.setText(i18n.tr("nginx.events_section"))
        self.log.setPlaceholderText(i18n.tr("nginx.events_placeholder"))
        self._clear_events_btn.setText(i18n.tr("nginx.clear_console"))
        self._export_btn.setText(i18n.tr("common.export"))
        self.download.retranslate()
        self.render_events()
        self.refresh()

    # ---------- 事件流 ----------

    def _on_event(self, event: dict) -> None:
        self._event_received.emit(event)

    def _render_event(self, _event: dict) -> None:
        self.render_events()

    def render_events(self) -> None:
        items = events.history(200)
        if not items:
            self.log.setHtml(
                f'<span style="color:#8b8b8b;">{escape(i18n.tr("nginx.events_empty"))}</span>'
            )
            return
        lines = []
        for ev in items:
            color = LEVEL_COLORS.get(ev["level"])
            style = f'color:{color};' if color else ""
            lines.append(
                f'<span style="{style}">[{escape(ev["time"])}] [{escape(ev["level"])}]</span> '
                f'<span style="color:#8b8b8b;">[{escape(ev["source"])}]</span> '
                f'{escape(ev["message"])}'
            )
        self.log.setHtml("<br>".join(lines))
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    def clear_events(self) -> None:
        events.clear()
        self.render_events()

    def export_events(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            i18n.tr("nginx.export_events_title"),
            "lanstack-events.log",
            i18n.tr("nginx.log_filter"),
        )
        if not path:
            return
        from pathlib import Path

        text = "\n".join(events.format_line(ev) for ev in events.history())
        try:
            Path(path).write_text(text + "\n", encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(self, i18n.tr("common.export_failed"), str(exc))
            return
        self._status(i18n.tr("nginx.events_exported", path=path))

    def _append(self, text: str) -> None:
        """兼容旧调用：把一行输出转成带级别/来源的结构化事件。"""
        msg = str(text).strip()
        if any(k in msg for k in ("失败", "错误", "有误", "Exception", "超时")):
            level = "ERROR"
        elif any(k in msg for k in ("通过", "成功", "已安装", "已卸载", "完成", "生效")):
            level = "SUCCESS"
        elif any(k in msg for k in ("提示", "警告", "请先")):
            level = "WARN"
        else:
            level = "INFO"
        events.publish(level, "nginx", msg)

    def _status(self, text: str) -> None:
        try:
            self.window().statusBar().showMessage(text, 5000)
        except Exception:  # noqa: BLE001
            pass

    # ---------- 刷新 ----------

    def refresh(self) -> None:
        installed = self.mgr.installed()
        self.install_widget.setVisible(not installed)
        self.manage_widget.setVisible(installed)
        if not installed:
            self.header.set_subtitle(i18n.tr("nginx.subtitle_uninstalled"))
            return
        version = self.mgr.version() or i18n.tr("common.unknown_version")
        running = self.mgr.running()
        state = i18n.tr("common.running" if running else "common.not_running")
        self.state.setText(i18n.tr("nginx.installed_state", version=version, state=state))
        self.state_dot.setProperty("kind", "green" if running else "gray")
        restyle(self.state_dot)
        self.state_badge.setText(
            i18n.tr("nginx.daemon_running") if running else i18n.tr("common.not_running")
        )
        self.state_badge.setProperty("kind", "green" if running else "gray")
        restyle(self.state_badge)
        self._update_toggle_btn(running)
        self.header.set_subtitle(i18n.tr("nginx.subtitle_ver", version=version, state=state))

        proc = self._nginx_process() if running else None
        self.info_labels["内核版本"].setText(f"Nginx {version} (Windows x64)")
        self.info_labels["主进程 PID"].setText(str(proc["pid"]) if proc else "—")
        self.path_label.setText(str(self.mgr.prefix))
        self.info_labels["主配置文件"].setText("conf/nginx.conf")
        self.info_labels["已运行"].setText(
            system_metrics.human_uptime(proc["uptime"]) if proc else "—"
        )
        mem = proc.get("memory_mb") if proc else None
        self.info_labels["内存占用"].setText(f"{mem:.1f} MB" if mem is not None else "—")

        rows = self._load_vhosts()
        ports = sorted({r[2] for r in rows if r[2]})
        self.info_labels["站点监听"].setText(
            i18n.tr("nginx.vhosts_summary", n=len(rows), ports=", ".join(ports[:4]) or "—")
        )
        self.vhost_badge.setText(i18n.tr("nginx.vhosts_badge", n=len(rows)))

    def _nginx_process(self) -> dict | None:
        """从 nginx.pid 读主进程号，再取真实的运行时长/内存；取不到返回 None。"""
        try:
            pid_path = self.mgr.prefix / "logs" / "nginx.pid"
            pid = int(pid_path.read_text(encoding="utf-8", errors="replace").strip())
        except (OSError, ValueError, AttributeError):
            return None
        return system_metrics.process_info(pid)

    def _load_vhosts(self) -> list[tuple[str, str, str, int]]:
        """把各站点片段里的 server_name / listen / fastcgi_pass 汇总成监听表。"""
        try:
            from core.site_manager import SiteManager, cgi_port_for

            rows = [
                (
                    s.get("name", ""),
                    s.get("host", ""),
                    str(s.get("port", "")),
                    cgi_port_for(s, self.php_stub()),
                )
                for s in SiteManager().list_sites()
            ]
        except Exception:  # noqa: BLE001 — 站点信息读不到就留空表
            rows = []
        running = self.mgr.running()
        for r, c, w in self._vhost_widgets:
            self.vhost_table.setCellWidget(r, c, None)
            w.hide()
            w.deleteLater()
        self._vhost_widgets.clear()
        self.vhost_table.setRowCount(len(rows))
        for i, (name, host, port, cgi) in enumerate(rows):
            self.vhost_table.setItem(i, 0, QTableWidgetItem(host))
            self.vhost_table.setItem(i, 1, QTableWidgetItem(f"{port} (HTTP)"))
            self.vhost_table.setItem(i, 2, QTableWidgetItem(f"127.0.0.1:{cgi}"))
            self.vhost_table.setItem(
                i,
                3,
                QTableWidgetItem(i18n.tr("nginx.proxy_ok" if running else "common.stopped")),
            )
            wrap = QWidget()
            row_l = QHBoxLayout(wrap)
            row_l.setContentsMargins(0, 2, 0, 2)
            row_l.setSpacing(2)
            test_btn = ghost(i18n.tr("nginx.row.test"))
            test_btn.setToolTip(i18n.tr("nginx.row.test_tip", host=host))
            test_btn.clicked.connect(lambda _checked=False, h=host: self._on_test_vhost(h))
            open_btn = ghost(i18n.tr("common.open"))
            open_btn.setToolTip(i18n.tr("nginx.row.open_tip", host=host, port=port))
            open_btn.clicked.connect(
                lambda _checked=False, h=host, p=port: webbrowser.open(f"http://{h}:{p}/")
            )
            cfg_btn = ghost(i18n.tr("nginx.row.cfg"))
            cfg_btn.setToolTip(i18n.tr("nginx.row.cfg_tip"))
            cfg_btn.clicked.connect(lambda _checked=False, n=name: self.goto_site.emit(n))
            for btn in (test_btn, open_btn, cfg_btn):
                btn.setMinimumWidth(42)
                row_l.addWidget(btn)
            self.vhost_table.setCellWidget(i, 4, wrap)
            self._vhost_widgets.append((i, 4, wrap))
        return rows

    def _test_vhost(self, host: str) -> None:
        """行内「测试」：结果进事件流，不弹窗打断操作。"""
        try:
            out = self.mgr.test_config()
        except Exception as exc:  # noqa: BLE001
            events.publish("ERROR", "nginx", f"{host} · 配置测试失败：{exc}")
            return
        self._apply_test_vhost(host, out)

    def _apply_test_vhost(self, host: str, payload: object) -> None:
        tail = (str(payload or "")).strip().splitlines()
        events.publish(
            "SUCCESS", "nginx", f"{host} · nginx -t 通过 · {tail[-1] if tail else '语法正常'}"
        )

    def _on_test_vhost(self, host: str) -> None:
        self.busy_run(
            i18n.tr("busy.nginx_test"),
            self.mgr.test_config,
            apply=lambda payload: self._apply_test_vhost(host, payload),
            on_error=lambda msg: events.publish(
                "ERROR", "nginx", f"{host} · 配置测试失败：{msg}"
            ),
        )

    def php_stub(self):
        """fastcgi 端口换算需要的 PHPManager；懒加载避免循环依赖。"""
        if not hasattr(self, "_php_stub_cache"):
            from core.php_manager import PHPManager

            self._php_stub_cache = PHPManager()
        return self._php_stub_cache

    def _update_toggle_btn(self, running: bool) -> None:
        """启动/停止共用一个按钮，按状态切换文案与样式。"""
        self.toggle_btn.setText(i18n.tr("common.stop" if running else "common.start"))
        role = "danger" if running else "primary"
        self.toggle_btn.setProperty("role", role)
        restyle(self.toggle_btn)

    # ---------- 安装 ----------

    def _work_load_versions(self) -> list:
        return self.mgr.available()

    def _apply_load_versions(self, payload: object) -> None:
        versions = payload if isinstance(payload, list) else []
        if not versions:
            QMessageBox.warning(self, i18n.tr("common.tip"), i18n.tr("nginx.msg.no_win_ver"))
            return
        self.version_box.clear()
        for version, _url in versions:
            self.version_box.addItem(version)
        self._append(f"官网可下载版本：{', '.join(v for v, _ in versions[:10])} …")

    def load_versions(self) -> None:
        try:
            versions = self._work_load_versions()
        except Exception as exc:  # noqa: BLE001
            _err(self, i18n.tr("nginx.msg.fetch_fail"), exc)
            return
        self._apply_load_versions(versions)

    def _on_load_versions_clicked(self) -> None:
        self.busy_run(
            i18n.tr("busy.nginx_versions"),
            self._work_load_versions,
            apply=self._apply_load_versions,
            err_title=i18n.tr("nginx.msg.fetch_fail"),
            buttons=(self.load_versions_btn,),
        )

    def install(self) -> None:
        if self.download.task is not None and self.download.task.isRunning():
            QMessageBox.information(self, i18n.tr("common.tip"), i18n.tr("common.download_busy"))
            return
        if not self.version_box.count():
            self.load_versions()
            if not self.version_box.count():
                return
        version = self.version_box.currentText()
        url = None
        try:
            for v, u in self.mgr.available(refresh=False):
                if v == version:
                    url = u
                    break
        except Exception:  # noqa: BLE001 — 取缓存失败时用默认地址
            url = None
        task = DownloadTask(lambda progress, cancel: self.mgr.install(version, url, progress, cancel))
        task.done.connect(lambda v: self._installed(v))
        task.failed.connect(lambda msg: self._failed(msg))
        self.download.start(task)

    def _installed(self, version: str) -> None:
        self.refresh()
        self._append(f"已安装 Nginx {version} 到 {self.mgr.prefix}")
        QMessageBox.information(
            self, i18n.tr("php.msg.install_done_title"), i18n.tr("nginx.msg.install_done", version=version)
        )

    def _failed(self, msg: str) -> None:
        self.download.reset(i18n.tr("common.failed"))
        self._append(f"失败：{msg}")
        _err(self, i18n.tr("nginx.msg.install_fail"), Exception(msg))

    # ---------- 卸载 ----------

    def _confirm_uninstall(self) -> bool:
        version = self.mgr.version() or ""
        answer = QMessageBox.question(
            self,
            i18n.tr("nginx.msg.uninstall_title"),
            i18n.tr("nginx.msg.uninstall_confirm", version=version),
        )
        return answer == QMessageBox.StandardButton.Yes

    def _apply_uninstall(self, version: str) -> None:
        self._append(f"已卸载 Nginx {version}")
        self.refresh()

    def uninstall(self) -> None:
        version = self.mgr.version() or ""
        if not self._confirm_uninstall():
            return
        try:
            self.mgr.uninstall()
        except Exception as exc:  # noqa: BLE001
            _err(self, i18n.tr("nginx.msg.uninstall_fail"), exc)
            return
        self._apply_uninstall(version)

    def _on_uninstall_clicked(self) -> None:
        version = self.mgr.version() or ""
        if not self._confirm_uninstall():
            return
        self.busy_run(
            i18n.tr("busy.nginx_uninstall"),
            self.mgr.uninstall,
            apply=lambda _payload: self._apply_uninstall(version),
            err_title=i18n.tr("nginx.msg.uninstall_fail"),
            buttons=(self.uninstall_btn,),
        )

    # ---------- 进程 ----------

    def _work_run(self, start: bool) -> None:
        """线程安全：只做进程启停 + 守护期望状态 + 事件。"""
        watchdog = getattr(self, "watchdog", None)
        if start:
            self.mgr.start()
            if watchdog is not None:
                watchdog.set_desired_running(True, reset=True)
            events.publish("SUCCESS", "nginx", i18n.tr("site.msg.nginx_started"))
        else:
            self.mgr.stop()
            if watchdog is not None:
                watchdog.set_desired_running(False)
            events.publish("SYSTEM", "nginx", i18n.tr("site.msg.nginx_stopped"))

    def _fail_run(self, start: bool, message: str) -> None:
        if start:
            self._append(message)
            _err(self, i18n.tr("site.msg.start_fail"), message)
        else:
            events.publish("ERROR", "nginx", f"停止失败：{message}")
            _err(self, i18n.tr("site.msg.stop_fail"), message)
        self.refresh()

    def toggle_run(self) -> None:
        """按当前状态启动或停止。"""
        start = not self.mgr.running()
        try:
            self._work_run(start)
        except Exception as exc:  # noqa: BLE001
            self._fail_run(start, str(exc))
            return
        self.refresh()

    def _on_toggle_run_clicked(self) -> None:
        start = not self.mgr.running()
        self.busy_run(
            i18n.tr("busy.nginx_start" if start else "busy.nginx_stop"),
            lambda: self._work_run(start),
            apply=lambda _payload: self.refresh(),
            on_error=lambda msg: self._fail_run(start, msg),
            buttons=(self.toggle_btn,),
            detail=i18n.tr("busy.detail.stack"),
        )

    def _work_reload(self) -> None:
        self.mgr.reload()
        events.publish("SUCCESS", "nginx", i18n.tr("site.msg.reloaded"))

    def _fail_reload(self, message: str) -> None:
        self._append(message)
        _err(self, i18n.tr("site.msg.reload_fail"), message)
        self.refresh()

    def reload(self) -> None:
        try:
            self._work_reload()
        except Exception as exc:  # noqa: BLE001
            self._fail_reload(str(exc))
            return
        self.refresh()

    def _on_reload_clicked(self) -> None:
        self.busy_run(
            i18n.tr("busy.nginx_reload"),
            self._work_reload,
            apply=lambda _payload: self.refresh(),
            on_error=self._fail_reload,
            buttons=(self._reload_btn,),
        )

    def _work_test_config(self) -> str:
        return self.mgr.test_config()

    def _apply_test_config(self, payload: object) -> None:
        self._append(str(payload) or i18n.tr("site.msg.nginx_t_ok"))
        self._status(i18n.tr("nginx.msg.test_ok_status"))

    def _fail_test_config(self, message: str) -> None:
        self._append(message)
        _err(self, i18n.tr("site.msg.conf_invalid"), message)

    def test_config(self) -> None:
        try:
            output = self._work_test_config()
        except Exception as exc:  # noqa: BLE001
            self._fail_test_config(str(exc))
            return
        self._apply_test_config(output)

    def _on_test_config_clicked(self) -> None:
        self.busy_run(
            i18n.tr("busy.nginx_test"),
            self._work_test_config,
            apply=self._apply_test_config,
            on_error=self._fail_test_config,
            buttons=(self._test_btn,),
        )


def _err(parent, title: str, exc: Exception) -> None:
    QMessageBox.critical(parent, title, str(exc))
