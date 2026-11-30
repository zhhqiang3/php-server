"""首页：模块卡片概览 + 快捷操作，点卡片跳到对应页签。

按 Stitch 导出稿：2 列富内容卡片网格——
站点卡列出站点行、PHP 卡列出版本队列、Nginx 卡是信息格、
Hosts 卡列出解析记录行；每卡右上角状态点、footer 操作按钮。
"""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.log_manager import nginx_logs, php_logs
from gui.ui import (
    Card,
    PageHeader,
    badge,
    dot,
    mono_chip,
    primary,
    restyle,
    row_card,
)


class HomePage(QWidget):
    # 点卡片请求跳转，携带目标页 widget；主窗口负责切页签
    navigate = pyqtSignal(object)

    def __init__(self, site_page, php_page, nginx_page, hosts_page, log_page) -> None:
        super().__init__()
        self.site_page = site_page
        self.php_page = php_page
        self.nginx_page = nginx_page
        self.hosts_page = hosts_page
        self.log_page = log_page

        self.header = PageHeader("首页", "本地开发环境与服务运行状态总览")

        self.site_card = self._make_card("站点", site_page)
        self.php_card = self._make_card("PHP", php_page)
        self.nginx_card = self._make_card("Nginx", nginx_page)
        self.hosts_card = self._make_card("Hosts", hosts_page)
        self.log_card = self._make_card("日志", log_page)

        # 站点卡：新增站点 / 重载配置（footer 追加「打开站点页」导航）
        self.add_site_btn = primary("新增站点…")
        self.add_site_btn.clicked.connect(self._add_site)
        self.site_card.add_action(self.add_site_btn)
        reload_btn = primary("重载配置")
        reload_btn.clicked.connect(self._reload)
        self.site_card.add_action(reload_btn)

        # Nginx 卡：启动/停止共用一个按钮，按状态切换
        self.nginx_toggle = primary("启动")
        self.nginx_toggle.clicked.connect(self._toggle_nginx)
        self.nginx_card.add_action(self.nginx_toggle)

        # 各卡 footer 操作条（设计稿：底部按钮行）
        php_list_btn = QPushButton("查看版本列表")
        php_list_btn.clicked.connect(lambda: self.navigate.emit(self.php_page))
        php_install_btn = primary("安装新版本")
        php_install_btn.clicked.connect(lambda: self.navigate.emit(self.php_page))
        self.php_card.add_footer_stretch()
        self.php_card.add_footer(php_list_btn)
        self.php_card.add_footer(php_install_btn)

        nginx_reload_btn = QPushButton("重载配置")
        nginx_reload_btn.clicked.connect(self._reload)
        self.nginx_card.add_footer_stretch()
        self.nginx_card.add_footer(nginx_reload_btn)

        hosts_open_btn = QPushButton("打开 Hosts 页")
        hosts_open_btn.clicked.connect(lambda: self.navigate.emit(self.hosts_page))
        self.hosts_card.add_footer_stretch()
        self.hosts_card.add_footer(hosts_open_btn)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        grid.addWidget(self.site_card, 0, 0)
        grid.addWidget(self.php_card, 0, 1)
        grid.addWidget(self.nginx_card, 1, 0)
        grid.addWidget(self.hosts_card, 1, 1)
        grid.addWidget(self.log_card, 2, 0, 1, 2)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(12)
        layout.addWidget(self.header)
        layout.addLayout(grid)
        layout.addStretch(1)

        self.refresh()

    # ---------- 卡片 ----------

    def _make_card(self, title: str, target: QWidget) -> Card:
        card = Card(title)
        card.clicked.connect(lambda: self.navigate.emit(target))
        return card

    # ---------- 行条构造 ----------

    def _row(self) -> QFrame:
        return row_card()

    @staticmethod
    def _h(*widgets, stretch_after: int | None = None) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(10, 6, 10, 6)
        row.setSpacing(10)
        for w in widgets:
            row.addWidget(w)
        if stretch_after is not None:
            row.addStretch(stretch_after)
        return row

    # ---------- 快捷操作 ----------

    def _add_site(self) -> None:
        self.site_page.add()
        self.refresh()

    def _reload(self) -> None:
        self.site_page.reload()
        self.refresh()

    def _toggle_nginx(self) -> None:
        self.site_page.toggle_nginx()
        self.refresh()

    def _use_version(self, version: str) -> None:
        """首页版本队列里的「切换至此」。"""
        try:
            self.php_page.mgr.use(version)
        except Exception:  # noqa: BLE001 — 切换失败保持原状
            return
        self.php_page.changed.emit()
        self.refresh()

    # ---------- 刷新 ----------

    def refresh(self) -> None:
        sites = self.site_page.sites.list_sites()
        running = self.site_page.nginx.running()
        try:
            cgi_ports = dict(self.site_page.cgi.running_ports())
        except Exception:  # noqa: BLE001 — 状态读不到时按空处理
            cgi_ports = {}

        # ---- 站点卡 ----
        self.site_card.clear_rows()
        for site in sites[:5]:
            row = self._row()
            status_running = running
            row.setLayout(
                self._h(
                    dot("green" if status_running else "gray"),
                    QLabel(str(site.get("name", ""))),
                    QLabel(
                        f"PHP {site.get('php', '?')} · 端口 {site.get('port', '?')}"
                    ),
                    badge("运行中" if status_running else "已停止", "green" if status_running else "gray"),
                )
            )
            row.layout().itemAt(2).widget().setStyleSheet("color: #8b8b8b;")
            self.site_card.add_row(row)
        n_cgi = len(cgi_ports)
        self.site_card.body.setText(
            f"{len(sites)} 个站点"
            f" · Nginx {'运行中' if running else '未运行'}"
            f" · php-cgi {n_cgi} 个"
        )
        self.site_card.set_badge(f"{len(sites)} 个站点", "blue")
        self.site_card.set_dot("green" if running else "gray", "Nginx 运行状态")

        # ---- PHP 卡 ----
        self.php_card.clear_rows()
        mgr = self.php_page.mgr
        installed = mgr.installed()
        active = mgr.active()
        for version in installed[:4]:
            row = self._row()
            is_active = version == active
            line = self._h(
                QLabel("✓" if is_active else "○"),
                QLabel(version),
                badge(
                    "当前使用" if is_active else "已安装",
                    "blue" if is_active else "gray",
                ),
            )
            line.addStretch(1)
            cgi = cgi_ports.get(version)
            if cgi:
                line.addWidget(mono_chip(f":{cgi}"))
            if not is_active:
                switch_btn = QPushButtonLink(f"切换至此 {version}")
                switch_btn.clicked.connect(lambda _=False, v=version: self._use_version(v))
                line.addWidget(switch_btn)
            row.setLayout(line)
            self.php_card.add_row(row)
        self.php_card.body.setText(
            f"当前版本 {active or '未选择'} · 已安装 {len(installed)} 个"
        )
        self.php_card.set_badge(
            f"当前 {active or '未选择'}", "blue" if active else "gray"
        )
        self.php_card.set_dot("green" if active else "yellow", "PHP 就绪状态")

        # ---- Nginx 卡 ----
        ngr = self.nginx_page.mgr
        self.nginx_card.clear_rows()
        if ngr.installed():
            nrunning = ngr.running()
            self.nginx_card.body.setText(
                f"Nginx {ngr.version() or '未知版本'}"
                f" · {'运行中' if nrunning else '未运行'}"
            )
            self.nginx_card.set_badge(
                "运行中" if nrunning else "未运行", "green" if nrunning else "gray"
            )
            self.nginx_card.set_dot("green" if nrunning else "gray", "Nginx 进程状态")
            self.nginx_toggle.setVisible(True)
            self._sync_toggle_btn(nrunning)
            # 信息行：版本 + 站点监听端口
            ports = sorted({str(s.get("port")) for s in sites if s.get("port")})
            row = self._row()
            line = self._h(
                QLabel("版本"), QLabel(ngr.version() or "未知"),
                QLabel("监听端口"),
            )
            line.addStretch(1)
            for p in ports[:6]:
                line.addWidget(mono_chip(p))
            row.setLayout(line)
            self.nginx_card.add_row(row)
        else:
            self.nginx_card.body.setText("未安装 —— 到 Nginx 页下载安装")
            self.nginx_card.set_badge("未安装", "yellow")
            self.nginx_card.set_dot(None)
            self.nginx_toggle.setVisible(False)

        # ---- Hosts 卡 ----
        self.hosts_card.clear_rows()
        try:
            entries = self.hosts_page.mgr.entries()
        except Exception:  # noqa: BLE001
            entries = []
        for ip, host in entries[:4]:
            row = self._row()
            row.setLayout(
                self._h(
                    QLabel(f"{ip} → {host}"),
                )
            )
            row.layout().itemAt(0).widget().setStyleSheet("color: #c8c8c8;")
            row.layout().addStretch(1)
            row.layout().addWidget(badge("已生效", "green"))
            self.hosts_card.add_row(row)
        self.hosts_card.body.setText(f"{len(entries)} 条记录")
        self.hosts_card.set_badge(f"{len(entries)} 条记录", "gray")

        # ---- 日志卡 ----
        n_logs = len(nginx_logs()) + (len(php_logs(active)) if active else 0)
        self.log_card.body.setText(f"{n_logs} 个日志文件")
        self.log_card.set_badge(f"{n_logs} 个文件", "gray")

    def _sync_toggle_btn(self, running: bool) -> None:
        """按 Nginx 运行状态切换启停按钮文案与样式（设计稿：停止为红色填充）。"""
        self.nginx_toggle.setText("停止" if running else "启动")
        self.nginx_toggle.setProperty("role", "danger-filled" if running else "primary")
        restyle(self.nginx_toggle)


class QPushButtonLink(QLabel):
    """看起来像链接按钮的 QLabel（用于版本行的「切换至此」）。"""

    clicked = pyqtSignal()

    def __init__(self, text: str) -> None:
        super().__init__(f"<a href='#'>{text}</a>")
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet("color: #3f92d9; background: transparent; border: none;")

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)
