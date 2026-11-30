"""Nginx 页：未安装时只给安装交互，已安装后管理运行与卸载。"""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

import webbrowser  # noqa: E402

from PyQt6.QtWidgets import (  # noqa: E402
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.nginx_manager import NginxManager
from gui.ui import PageHeader, card_panel, danger, dot, primary
from gui.widgets import DownloadBar, DownloadTask


class NginxPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.mgr = NginxManager()

        # --- 安装区（未安装时显示：引导安装卡片） ---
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
        self.path_label = QLabel(str(self.mgr.prefix))
        self.path_label.setStyleSheet("color: #888; background: transparent; border: none;")

        self.toggle_btn = primary("启动")
        self.toggle_btn.clicked.connect(self.toggle_run)
        reload_btn = QPushButton("重载配置")
        reload_btn.clicked.connect(self.reload)
        test_btn = QPushButton("测试配置")
        test_btn.clicked.connect(self.test_config)
        self.uninstall_btn = danger("卸载", "删除 data/nginx 整个目录")
        self.uninstall_btn.clicked.connect(self.uninstall)

        manage_row = QHBoxLayout()
        manage_row.setContentsMargins(0, 0, 0, 0)
        manage_row.setSpacing(8)
        manage_row.addWidget(self.toggle_btn)
        manage_row.addWidget(reload_btn)
        manage_row.addWidget(test_btn)
        manage_row.addStretch(1)
        manage_row.addWidget(self.uninstall_btn)

        # 站点监听表：server_name / listen / fastcgi_pass / 状态 / 快捷动作
        self.vhost_table = QTableWidget(0, 5)
        self.vhost_table.setHorizontalHeaderLabels(
            ["server_name", "listen", "upstream (fastcgi_pass)", "状态", "快捷动作"]
        )
        self.vhost_table.verticalHeader().setVisible(False)
        self.vhost_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.vhost_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.vhost_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.vhost_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.vhost_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.vhost_table.setMaximumHeight(180)

        vhost_title = QLabel("站点监听 (vHosts & Upstream)")
        vhost_title.setStyleSheet("font-weight: 600; background: transparent; border: none;")
        vhost_hint = QLabel("来自各站点的 site.conf 片段；站点增删改后自动重载 Nginx")
        vhost_hint.setStyleSheet("color: #888; background: transparent; border: none;")

        manage_layout = QVBoxLayout(self.manage_widget)
        manage_layout.setContentsMargins(0, 0, 0, 0)
        manage_layout.setSpacing(10)
        state_row = QHBoxLayout()
        state_row.setSpacing(10)
        state_row.addWidget(self.state_dot)
        state_row.addWidget(self.state)
        state_row.addStretch(1)
        manage_layout.addLayout(state_row)
        manage_layout.addWidget(self.path_label)
        manage_layout.addLayout(manage_row)
        manage_layout.addWidget(vhost_title)
        manage_layout.addWidget(self.vhost_table)
        manage_layout.addWidget(vhost_hint)

        status_card = card_panel()
        status_layout = QVBoxLayout(status_card)
        status_layout.setContentsMargins(14, 12, 14, 12)
        status_layout.setSpacing(10)
        status_layout.addWidget(self.manage_widget)
        status_layout.addStretch(1)

        self.download = DownloadBar()
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setFontFamily("Consolas")
        self.log.setPlaceholderText("nginx -v / -t、启动错误等输出会显示在这里")

        events_title = QLabel("最近事件")
        events_title.setStyleSheet("font-weight: 600; background: transparent; border: none;")
        events_card = card_panel()
        events_layout = QVBoxLayout(events_card)
        events_layout.setContentsMargins(12, 12, 12, 12)
        events_layout.setSpacing(8)
        events_layout.addWidget(events_title)
        events_layout.addWidget(self.log, 1)

        self.header = PageHeader("Nginx", "本地反向代理与虚拟主机服务")
        self.header.add_tag("vHosts / Reverse Proxy")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)
        layout.addWidget(self.header)
        layout.addWidget(self.install_widget)
        layout.addWidget(status_card, 1)
        layout.addWidget(self.download)
        layout.addWidget(events_card, 1)

        self.refresh()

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
        from gui.ui import restyle

        restyle(self.state_dot)
        self._update_toggle_btn(running)
        self.header.set_subtitle(f"Nginx {version} · {state}")
        self._load_vhosts()

    def _load_vhosts(self) -> None:
        """把各站点片段里的 server_name / listen / fastcgi_pass 汇总成监听表。"""
        try:
            from core.site_manager import SiteManager, cgi_port_for

            rows = [
                (s.get("host", ""), str(s.get("port", "")), cgi_port_for(s, self.php_stub()))
                for s in SiteManager().list_sites()
            ]
        except Exception:  # noqa: BLE001 — 站点信息读不到就留空表
            rows = []
        running = self.mgr.running()
        self.vhost_table.setRowCount(len(rows))
        for i, (host, port, cgi) in enumerate(rows):
            self.vhost_table.setItem(i, 0, QTableWidgetItem(host))
            self.vhost_table.setItem(i, 1, QTableWidgetItem(f"{port} (HTTP)"))
            self.vhost_table.setItem(i, 2, QTableWidgetItem(f"127.0.0.1:{cgi}"))
            self.vhost_table.setItem(i, 3, QTableWidgetItem("正常代理" if running else "已停止"))
            # 快捷动作：打开站点
            wrap = QWidget()
            row_l = QHBoxLayout(wrap)
            row_l.setContentsMargins(0, 2, 0, 2)
            row_l.setSpacing(6)
            open_btn = QPushButton("打开")
            open_btn.setToolTip(f"浏览器访问 http://{host}:{port}/")
            open_btn.clicked.connect(
                lambda _=False, h=host, p=port: webbrowser.open(f"http://{h}:{p}/")
            )
            row_l.addWidget(open_btn)
            self.vhost_table.setCellWidget(i, 4, wrap)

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
        from gui.ui import restyle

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
            except Exception as exc:  # noqa: BLE001
                _err(self, "停止失败", exc)
        else:
            try:
                self.mgr.start()
            except Exception as exc:  # noqa: BLE001
                self._append(str(exc))
                _err(self, "启动失败", exc)
        self.refresh()

    def reload(self) -> None:
        try:
            self.mgr.reload()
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
        QMessageBox.information(self, "配置正常", output or "nginx -t 通过")

    def _append(self, text: str) -> None:
        self.log.append(text)


def _err(parent, title: str, exc: Exception) -> None:
    QMessageBox.critical(parent, title, str(exc))
