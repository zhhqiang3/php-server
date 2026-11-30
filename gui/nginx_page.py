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

from core import events, system_metrics
from core.nginx_manager import NginxManager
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


class NginxPage(QWidget):
    # vHost 行「配置」按钮：请求主窗口跳到站点页并选中该站点
    goto_site = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__()
        self.mgr = NginxManager()

        # --- 安装区（未安装时显示） ---
        self.install_widget = card_panel()
        self.version_box = QComboBox()
        self.version_box.setMinimumWidth(160)
        self.load_versions_btn = QPushButton("刷新版本列表")
        self.load_versions_btn.clicked.connect(self.load_versions)
        install_btn = primary("下载并安装")
        install_btn.clicked.connect(self.install)

        install_inner = QVBoxLayout(self.install_widget)
        install_inner.setContentsMargins(12, 12, 12, 12)
        install_inner.setSpacing(10)
        install_title = QLabel("尚未安装 Nginx")
        install_title.setStyleSheet("font-weight: 600; background: transparent; border: none;")
        install_note = QLabel("从 nginx.org 下载一个 Windows 版安装到 data/nginx/，全程内联进度条。")
        install_note.setStyleSheet("color: #888; background: transparent; border: none;")
        install_form = QHBoxLayout()
        install_form.setContentsMargins(0, 0, 0, 0)
        install_form.setSpacing(8)
        install_form.addWidget(QLabel("官网版本"))
        install_form.addWidget(self.version_box, 1)
        install_form.addWidget(self.load_versions_btn)
        install_form.addWidget(install_btn)
        install_inner.addWidget(install_title)
        install_inner.addWidget(install_note)
        install_inner.addLayout(install_form)

        # --- 管理区（已安装时显示） ---
        self.manage_widget = QWidget()
        self.state = QLabel()
        self.state.setStyleSheet(
            "font-size: 13pt; font-weight: 600; background: transparent; border: none;"
        )
        self.state_dot = dot("gray", "Nginx 运行状态")
        self.state_badge = badge("未运行", "gray")
        self.path_label = QLabel(str(self.mgr.prefix))
        self.path_label.setStyleSheet("background: transparent; border: none;")

        self.toggle_btn = primary("启动")
        self.toggle_btn.clicked.connect(self.toggle_run)
        reload_btn = QPushButton("重载")
        reload_btn.clicked.connect(self.reload)
        test_btn = QPushButton("测试配置")
        test_btn.clicked.connect(self.test_config)
        self.uninstall_btn = danger("卸载", "删除 data/nginx 整个目录")
        self.uninstall_btn.clicked.connect(self.uninstall)

        state_row = QHBoxLayout()
        state_row.setSpacing(10)
        state_row.addWidget(self.state_dot)
        state_row.addWidget(self.state)
        state_row.addWidget(self.state_badge)
        state_row.addStretch(1)

        # 稿面信息格：键在上、值在下；全部来自真实进程/配置
        self.info_labels: dict[str, QLabel] = {}
        info_grid = QGridLayout()
        info_grid.setContentsMargins(0, 4, 0, 4)
        info_grid.setHorizontalSpacing(18)
        info_grid.setVerticalSpacing(6)
        info_keys = [
            ("内核版本", "版本架构"),
            ("主进程 PID", "MASTER PID"),
            ("安装根目录", "PREFIX"),
            ("主配置文件", "CONF"),
            ("已运行", "UPTIME"),
            ("内存占用", "MEMORY"),
            ("站点监听", "VHOSTS"),
        ]
        for col, (key, caption) in enumerate(info_keys):
            value = self.path_label if key == "安装根目录" else QLabel("—")
            if key != "安装根目录":
                value.setStyleSheet("background: transparent; border: none;")
            self.info_labels[key] = value
            box = QWidget()
            box_layout = QVBoxLayout(box)
            box_layout.setContentsMargins(0, 0, 0, 0)
            box_layout.setSpacing(2)
            box_layout.addWidget(section_title(caption))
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
            ["SERVER_NAME", "LISTEN (端口/协议)", "UPSTREAM (fastcgi_pass)", "状态", "快捷动作"]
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
        self.vhost_table.setColumnWidth(4, 150)
        self.vhost_table.setMaximumHeight(180)

        vhost_card = card_panel()
        vhost_layout = QVBoxLayout(vhost_card)
        vhost_layout.setContentsMargins(12, 10, 12, 10)
        vhost_layout.setSpacing(8)
        vhost_head = QHBoxLayout()
        vhost_head.setSpacing(8)
        vhost_head.addWidget(section_title("站点监听 (vHosts & Upstream)"))
        self.vhost_badge = badge("0 个已注册", "gray")
        vhost_head.addWidget(self.vhost_badge)
        vhost_head.addStretch(1)
        vhost_layout.addLayout(vhost_head)
        vhost_layout.addWidget(self.vhost_table)
        vhost_hint = QLabel("来自各站点的 site.conf 片段；站点增删改后自动重载 Nginx")
        vhost_hint.setStyleSheet("color: #8b8b8b; background: transparent; border: none;")
        vhost_layout.addWidget(vhost_hint)

        # --- 最近事件（结构化事件流，非磁盘日志文本） ---
        self.download = DownloadBar()
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setFontFamily("Consolas")
        self.log.setPlaceholderText("启动、重载、测试配置等操作会实时出现在这里")

        clear_events_btn = ghost("清空控制台")
        clear_events_btn.clicked.connect(self.clear_events)
        export_btn = ghost("导出")
        export_btn.clicked.connect(self.export_events)
        events_card = card_panel()
        events_layout = QVBoxLayout(events_card)
        events_layout.setContentsMargins(12, 10, 12, 10)
        events_layout.setSpacing(8)
        events_head = QHBoxLayout()
        events_head.setSpacing(8)
        events_head.addWidget(section_title("最近事件 (Event Log)"))
        events_head.addWidget(badge("STREAMING", "green"))
        events_head.addStretch(1)
        events_head.addWidget(clear_events_btn)
        events_head.addWidget(export_btn)
        events_layout.addLayout(events_head)
        events_layout.addWidget(self.log, 1)

        # --- 标题栏 ---
        self.header = PageHeader("Nginx", "本地反向代理与虚拟主机服务")
        self.header.add_tag("vHosts / Reverse Proxy")
        self.header.add_actions([test_btn, reload_btn, self.toggle_btn, self.uninstall_btn])

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        layout.addWidget(self.header)
        layout.addWidget(self.install_widget)
        layout.addWidget(status_card)
        layout.addWidget(self.download)
        layout.addWidget(vhost_card, 1)
        layout.addWidget(events_card, 1)

        events.subscribe(self._on_event)
        self.render_events()
        self.refresh()

    # ---------- 事件流 ----------

    def _on_event(self, _event: dict) -> None:
        self.render_events()

    def render_events(self) -> None:
        items = events.history(200)
        if not items:
            self.log.setHtml(
                '<span style="color:#8b8b8b;">暂无事件 · 启动、重载、测试配置等操作会实时出现在这里</span>'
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
            self, "导出事件", "lanstack-events.log", "日志文件 (*.log);;文本文件 (*.txt)"
        )
        if not path:
            return
        from pathlib import Path

        text = "\n".join(events.format_line(ev) for ev in events.history())
        try:
            Path(path).write_text(text + "\n", encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(self, "导出失败", str(exc))
            return
        self._status(f"事件已导出到 {path}")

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
            self.header.set_subtitle("尚未安装 —— 选择官网版本后点「下载并安装」")
            return
        version = self.mgr.version() or "未知版本"
        running = self.mgr.running()
        state = "运行中" if running else "未运行"
        self.state.setText(f"已安装 Nginx {version}    {state}")
        self.state_dot.setProperty("kind", "green" if running else "gray")
        restyle(self.state_dot)
        self.state_badge.setText("Daemon · 运行中" if running else "未运行")
        self.state_badge.setProperty("kind", "green" if running else "gray")
        restyle(self.state_badge)
        self._update_toggle_btn(running)
        self.header.set_subtitle(f"Nginx {version} · {state}")

        proc = self._nginx_process()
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
            f"{len(rows)} 个 · 端口 {', '.join(ports[:4]) or '—'}"
        )
        self.vhost_badge.setText(f"{len(rows)} 个已注册")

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
        self.vhost_table.setRowCount(len(rows))
        for i, (name, host, port, cgi) in enumerate(rows):
            self.vhost_table.setItem(i, 0, QTableWidgetItem(host))
            self.vhost_table.setItem(i, 1, QTableWidgetItem(f"{port} (HTTP)"))
            self.vhost_table.setItem(i, 2, QTableWidgetItem(f"127.0.0.1:{cgi}"))
            self.vhost_table.setItem(
                i, 3, QTableWidgetItem("正常代理" if running else "已停止")
            )
            wrap = QWidget()
            row_l = QHBoxLayout(wrap)
            row_l.setContentsMargins(0, 2, 0, 2)
            row_l.setSpacing(2)
            test_btn = ghost("测试")
            test_btn.setToolTip(f"检查 {host} 所在 Nginx 配置")
            test_btn.clicked.connect(lambda _checked=False, h=host: self._test_vhost(h))
            open_btn = ghost("打开")
            open_btn.setToolTip(f"浏览器访问 http://{host}:{port}/")
            open_btn.clicked.connect(
                lambda _checked=False, h=host, p=port: webbrowser.open(f"http://{h}:{p}/")
            )
            cfg_btn = ghost("配置")
            cfg_btn.setToolTip("跳到站点页编辑该站点的配置片段")
            cfg_btn.clicked.connect(lambda _checked=False, n=name: self.goto_site.emit(n))
            for btn in (test_btn, open_btn, cfg_btn):
                btn.setFixedWidth(42)
                row_l.addWidget(btn)
            self.vhost_table.setCellWidget(i, 4, wrap)
        return rows

    def _test_vhost(self, host: str) -> None:
        """行内「测试」：结果进事件流，不弹窗打断操作。"""
        try:
            out = self.mgr.test_config()
        except Exception as exc:  # noqa: BLE001
            events.publish("ERROR", "nginx", f"{host} · 配置测试失败：{exc}")
            return
        tail = (out or "").strip().splitlines()
        events.publish("SUCCESS", "nginx", f"{host} · nginx -t 通过 · {tail[-1] if tail else '语法正常'}")

    def php_stub(self):
        """fastcgi 端口换算需要的 PHPManager；懒加载避免循环依赖。"""
        if not hasattr(self, "_php_stub_cache"):
            from core.php_manager import PHPManager

            self._php_stub_cache = PHPManager()
        return self._php_stub_cache

    def _update_toggle_btn(self, running: bool) -> None:
        """启动/停止共用一个按钮，按状态切换文案与样式。"""
        self.toggle_btn.setText("停止" if running else "启动")
        role = "danger" if running else "primary"
        self.toggle_btn.setProperty("role", role)
        restyle(self.toggle_btn)

    # ---------- 安装 ----------

    def load_versions(self) -> None:
        try:
            versions = self.mgr.available()
        except Exception as exc:  # noqa: BLE001
            _err(self, "获取版本失败", exc)
            return
        if not versions:
            QMessageBox.warning(self, "提示", "nginx.org 上没有解析到 Windows 版本")
            return
        self.version_box.clear()
        for version, _url in versions:
            self.version_box.addItem(version)
        self._append(f"官网可下载版本：{', '.join(v for v, _ in versions[:10])} …")

    def install(self) -> None:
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
        QMessageBox.information(self, "安装完成", f"Nginx {version} 已安装")

    def _failed(self, msg: str) -> None:
        self.download.reset("失败")
        self._append(f"失败：{msg}")
        _err(self, "安装失败", Exception(msg))

    # ---------- 卸载 ----------

    def uninstall(self) -> None:
        version = self.mgr.version() or ""
        answer = QMessageBox.question(
            self,
            "卸载 Nginx",
            f"卸载 Nginx {version}？\n\n"
            "· 程序目录 data/nginx 会被整个删除\n"
            "· 运行中会先自动停止\n"
            "· 各站点的配置片段保留，重装后自动恢复\n",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.mgr.uninstall()
        except Exception as exc:  # noqa: BLE001
            _err(self, "卸载失败", exc)
            return
        self._append(f"已卸载 Nginx {version}")
        self.refresh()

    # ---------- 进程 ----------

    def toggle_run(self) -> None:
        """按当前状态启动或停止。"""
        if self.mgr.running():
            try:
                self.mgr.stop()
                events.publish("SYSTEM", "nginx", "Nginx 已停止")
            except Exception as exc:  # noqa: BLE001
                events.publish("ERROR", "nginx", f"停止失败：{exc}")
                _err(self, "停止失败", exc)
        else:
            try:
                self.mgr.start()
                events.publish("SUCCESS", "nginx", "Nginx 已启动")
            except Exception as exc:  # noqa: BLE001
                self._append(str(exc))
                _err(self, "启动失败", exc)
        self.refresh()

    def reload(self) -> None:
        try:
            self.mgr.reload()
            events.publish("SUCCESS", "nginx", "配置已重载并生效")
        except Exception as exc:  # noqa: BLE001
            self._append(str(exc))
            _err(self, "重载失败", exc)
        self.refresh()

    def test_config(self) -> None:
        try:
            output = self.mgr.test_config()
        except Exception as exc:  # noqa: BLE001
            self._append(str(exc))
            _err(self, "配置有误", exc)
            return
        self._append(output or "nginx -t 通过")
        self._status("nginx -t 通过 · 配置正常")


def _err(parent, title: str, exc: Exception) -> None:
    QMessageBox.critical(parent, title, str(exc))
