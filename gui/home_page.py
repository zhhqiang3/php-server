"""首页 / 控制台概览：顶部命令条 + 一键编排 + Bento 富信息卡片。

对齐 Stitch 导出的 index 稿：2 列卡片网格、每卡状态徽标 + 内容行 + footer 操作、
标题栏右侧一键启动服务 / 一键重启 / 刷新。稿面里的 CPU 4.2%、MEM 1.1GB、
PID 12480 等示意值一律换成 core.system_metrics 的真实采集，取不到就隐藏，
绝不回填假数据。卡片点击仍跳到对应页签。
"""

from __future__ import annotations

import os
import webbrowser

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core import events, system_metrics
from core.ini_editor import IniEditor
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
    section_title,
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

        # --- 标题栏：稿面「控制台概览」+ DAEMON ACTIVE + 三个全局操作 ---
        self.header = PageHeader("控制台概览", "本地开发环境与核心底层服务运行状态实时监控面板")
        self.header.add_tag("DAEMON ACTIVE")
        self.start_all_btn = QPushButton("一键启动服务")
        self.start_all_btn.setToolTip("启动 Nginx，并按站点配置对齐全部 php-cgi")
        self.start_all_btn.clicked.connect(self._start_all)
        self.restart_all_btn = QPushButton("一键重启")
        self.restart_all_btn.setToolTip("重载 Nginx 配置并重启全部 php-cgi")
        self.restart_all_btn.clicked.connect(self._restart_all)
        self.refresh_btn = QPushButton("刷新")
        self.refresh_btn.setFixedWidth(60)
        self.refresh_btn.setToolTip("刷新状态")
        self.refresh_btn.clicked.connect(self._do_refresh)
        self.header.add_actions([self.start_all_btn, self.restart_all_btn, self.refresh_btn])

        # --- 顶部命令条（稿面 WORKSPACE / LOCAL-DEV-STACK） ---
        self.command_bar = self._build_command_bar()

        # --- 五张富信息卡片（日志卡作为底部窄条跨两列） ---
        self.site_card = self._make_card("站点", site_page)
        self.php_card = self._make_card("PHP", php_page)
        self.nginx_card = self._make_card("Nginx", nginx_page)
        self.hosts_card = self._make_card("Hosts", hosts_page)
        self.log_card = self._make_card("日志", log_page)

        # 站点卡：卡片右上「新增站点 / 重载配置」；footer 用链接式按钮（不抢主操作）
        self.add_site_btn = primary("新增站点…")
        self.add_site_btn.clicked.connect(self._add_site)
        self.site_card.add_action(self.add_site_btn)
        reload_btn = QPushButton("重载配置")
        reload_btn.clicked.connect(self._reload)
        self.site_card.add_action(reload_btn)
        self.site_card.add_footer_stretch()
        open_sites = QPushButtonLink("打开站点页")
        open_sites.clicked.connect(lambda: self.navigate.emit(self.site_page))
        self.site_card.add_footer(open_sites)

        # Nginx 卡：启停共用一个按钮，按状态切换
        self.nginx_toggle = primary("启动")
        self.nginx_toggle.clicked.connect(self._toggle_nginx)
        self.nginx_card.add_action(self.nginx_toggle)
        nginx_reload_btn = QPushButton("重载配置")
        nginx_reload_btn.clicked.connect(self._reload)
        self.nginx_card.add_footer_stretch()
        self.nginx_card.add_footer(nginx_reload_btn)
        open_nginx = QPushButtonLink("打开 Nginx 页")
        open_nginx.clicked.connect(lambda: self.navigate.emit(self.nginx_page))
        self.nginx_card.add_footer(open_nginx)

        # PHP 卡 footer：查看版本列表 / 安装新版本
        php_list_btn = QPushButton("查看版本列表")
        php_list_btn.clicked.connect(lambda: self.navigate.emit(self.php_page))
        php_install_btn = primary("安装新版本")
        php_install_btn.clicked.connect(lambda: self.navigate.emit(self.php_page))
        self.php_card.add_footer(section_title("php.ini · 已生效"))
        self.php_card.add_footer_stretch()
        self.php_card.add_footer(php_list_btn)
        self.php_card.add_footer(php_install_btn)

        # Hosts 卡 footer：快速追加（跳到 Hosts 页并聚焦输入框）/ 打开 Hosts 页
        quick_add = QPushButton("快速追加")
        quick_add.clicked.connect(self._quick_add_host)
        hosts_open_btn = QPushButton("打开 Hosts 页")
        hosts_open_btn.clicked.connect(lambda: self.navigate.emit(self.hosts_page))
        self.hosts_card.add_footer(section_title("127.0.0.1 · 本地回环映射"))
        self.hosts_card.add_footer_stretch()
        self.hosts_card.add_footer(quick_add)
        self.hosts_card.add_footer(hosts_open_btn)

        self.log_card.add_footer_stretch()
        open_logs = QPushButtonLink("打开日志页")
        open_logs.clicked.connect(lambda: self.navigate.emit(self.log_page))
        self.log_card.add_footer(open_logs)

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
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        layout.addWidget(self.command_bar)
        layout.addWidget(self.header)
        layout.addLayout(grid)
        layout.addStretch(1)

        # 命令条上的 CPU / MEM 每 2 秒采一次真实值（首次只有基准，显示 —）
        self._metrics_timer = QTimer(self)
        self._metrics_timer.setInterval(2000)
        self._metrics_timer.timeout.connect(self._update_metrics)
        self._metrics_timer.start()

        self.refresh()

    # ---------- 构造辅助 ----------

    def _build_command_bar(self) -> QFrame:
        bar = QFrame()
        bar.setProperty("rowCard", True)
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 6, 12, 6)
        row.setSpacing(8)
        row.addWidget(section_title("WORKSPACE / LOCAL-DEV-STACK"))
        row.addWidget(mono_chip(os.environ.get("COMPUTERNAME") or "LOCAL"))
        row.addStretch(1)
        self._svc_badge = badge("● 服务就绪", "green")
        self._cpu_label = QLabel("CPU 采样中…")
        self._mem_label = QLabel("MEM —")
        for label in (self._cpu_label, self._mem_label):
            label.setStyleSheet("background: transparent; border: none;")
        row.addWidget(self._svc_badge)
        row.addWidget(self._cpu_label)
        row.addWidget(self._mem_label)
        return bar

    def _make_card(self, title: str, target: QWidget) -> Card:
        card = Card(title)
        card.clicked.connect(lambda: self.navigate.emit(target))
        return card

    def _row(self) -> QFrame:
        return row_card()

    @staticmethod
    def _h(*widgets, stretch_after: int | None = None) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(10, 5, 10, 5)
        row.setSpacing(8)
        for w in widgets:
            row.addWidget(w)
        if stretch_after is not None:
            row.addStretch(stretch_after)
        return row

    # ---------- 快捷操作 ----------

    def _status(self, text: str) -> None:
        try:
            self.window().statusBar().showMessage(text, 5000)
        except Exception:  # noqa: BLE001 — 独立页面没有状态栏时静默
            pass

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
        """版本队列里的「切换至此」：与 PHP 页共用同一切换入口。"""
        self.php_page.switch_to(version)
        self.refresh()

    def _quick_add_host(self) -> None:
        self.navigate.emit(self.hosts_page)
        try:
            self.hosts_page.host.setFocus()
            self.hosts_page.host.selectAll()
        except Exception:  # noqa: BLE001
            pass

    def _start_all(self) -> None:
        """稿面「一键启动服务」：Nginx 启动 + 按站点对齐全部 php-cgi。"""
        nginx, cgi = self.site_page.nginx, self.site_page.cgi
        try:
            if not nginx.installed():
                events.publish("WARN", "home", "Nginx 尚未安装，请先到 Nginx 页下载安装")
                self._status("Nginx 尚未安装，无法一键启动")
                return
            if not nginx.running():
                nginx.start()
                events.publish("SUCCESS", "nginx", "Nginx 已启动")
            started = cgi.sync_all()
            msg = f"一键启动完成：{len(started)} 个 php-cgi 已对齐"
            events.publish("SUCCESS", "home", msg)
            self._status(msg)
        except Exception as exc:  # noqa: BLE001
            events.publish("ERROR", "home", f"一键启动失败：{exc}")
            self._status(f"一键启动失败：{exc}")
        self.refresh()

    def _restart_all(self) -> None:
        """稿面「一键重启」：重载 Nginx + 重启全部 FastCGI 后端。"""
        nginx, cgi = self.site_page.nginx, self.site_page.cgi
        try:
            if not nginx.installed():
                events.publish("WARN", "home", "Nginx 尚未安装，无法重启")
                self._status("Nginx 尚未安装，无法重启")
                return
            nginx.reload()
            started = cgi.restart_all()
            msg = f"一键重启完成：配置已重载，{len(started)} 个 php-cgi 已重启"
            events.publish("SUCCESS", "home", msg)
            self._status(msg)
        except Exception as exc:  # noqa: BLE001
            events.publish("ERROR", "home", f"一键重启失败：{exc}")
            self._status(f"一键重启失败：{exc}")
        self.refresh()

    def _do_refresh(self) -> None:
        events.publish("INFO", "home", "刷新控制台状态")
        self.refresh()
        self._status("状态已刷新")

    def _update_metrics(self) -> None:
        cpu = system_metrics.cpu_percent()
        mem = system_metrics.memory()
        if cpu is not None:
            self._cpu_label.setText(f"CPU {cpu:.1f}%")
        if mem is not None:
            self._mem_label.setText(f"MEM {mem[0]:.1f} / {mem[1]:.1f}GB")

    # ---------- 刷新 ----------

    def refresh(self) -> None:
        sites = self.site_page.sites.list_sites()
        running = self.site_page.nginx.running()
        try:
            cgi_ports = dict(self.site_page.cgi.running_ports())
        except Exception:  # noqa: BLE001 — 状态读不到时按空处理
            cgi_ports = {}
        self._update_metrics()

        # ---- 服务徽标：Nginx + 至少一个 FastCGI 后端才算就绪 ----
        ready = running and bool(cgi_ports)
        self._svc_badge.setText("● 服务就绪" if ready else "● 服务未就绪")
        self._svc_badge.setProperty("kind", "green" if ready else "gray")
        restyle(self._svc_badge)

        # ---- 站点卡 ----
        self.site_card.clear_rows()
        for site in sites[:3]:
            host = str(site.get("host", ""))
            port = site.get("port", "")
            row = self._row()
            line = self._h(
                dot("green" if running else "gray"),
                QLabel(host),
                QLabel(f"PHP {site.get('php', '?')} · 端口 {port}"),
                badge("运行中" if running else "已停止", "green" if running else "gray"),
            )
            line.addStretch(1)
            open_link = QPushButtonLink("↗")
            open_link.setToolTip(f"在浏览器打开 http://{host}:{port}/")
            open_link.clicked.connect(
                lambda _checked=False, h=host, p=port: webbrowser.open(f"http://{h}:{p}/")
            )
            line.addWidget(open_link)
            row.setLayout(line)
            self.site_card.add_row(row)
        self.site_card.body.setText(
            f"{len(sites)} 个站点"
            f" · Nginx {'运行中' if running else '未运行'}"
            f" · php-cgi {len(cgi_ports)} 个"
        )
        self.site_card.set_badge(f"{len(sites)} 个站点", "blue")
        self.site_card.set_dot("green" if running else "gray", "Nginx 运行状态")

        # ---- PHP 卡 ----
        self.php_card.clear_rows()
        mgr = self.php_page.mgr
        installed = mgr.installed()
        active = mgr.active()
        # 运行时详情：OPcache / Xdebug 从 php.ini 真实读取，不写死的示意值
        opcache = xdebug = False
        if active:
            try:
                ini_text = IniEditor().read(active)
                opcache = (IniEditor.parse_value(ini_text, "opcache.enable") or "").strip() in (
                    "1", "On", "on"
                )
                xdebug = any(
                    "xdebug" in line.lower() and not line.strip().startswith((";", "#"))
                    for line in ini_text.splitlines()
                )
            except Exception:  # noqa: BLE001 — 读不到就不写这两项
                pass
        detail = self._row()
        detail_line = self._h(
            QLabel(f"PHP {active or '未选择'} (CLI / FastCGI)"),
            badge("OPcache 已启用" if opcache else "OPcache 未启用", "green" if opcache else "gray"),
            badge("Xdebug 已启用" if xdebug else "Xdebug 未启用", "green" if xdebug else "gray"),
        )
        detail_line.addStretch(1)
        if active:
            try:
                detail_line.addWidget(mono_chip(f":{mgr.cgi_port(active)}"))
            except Exception:  # noqa: BLE001
                pass
        detail.setLayout(detail_line)
        self.php_card.add_row(detail)

        for version in installed[:3]:
            row = self._row()
            is_active = version == active
            line = self._h(
                QLabel("✓" if is_active else "○"),
                QLabel(version),
                badge("当前使用" if is_active else "已安装", "blue" if is_active else "gray"),
            )
            line.addStretch(1)
            cgi = cgi_ports.get(version)
            if cgi:
                line.addWidget(mono_chip(f":{cgi}"))
            if not is_active:
                switch_btn = QPushButtonLink(f"切换至此 {version}")
                switch_btn.clicked.connect(lambda _checked=False, v=version: self._use_version(v))
                line.addWidget(switch_btn)
            row.setLayout(line)
            self.php_card.add_row(row)
        self.php_card.body.setText(
            f"当前版本 {active or '未选择'} · 已安装 {len(installed)} 个"
        )
        self.php_card.set_badge(f"当前 {active or '未选择'}", "blue" if active else "gray")
        self.php_card.set_dot("green" if active else "yellow", "PHP 就绪状态")

        # ---- Nginx 卡 ----
        ngr = self.nginx_page.mgr
        self.nginx_card.clear_rows()
        if ngr.installed():
            nrunning = ngr.running()
            version = ngr.version() or "未知版本"
            self.nginx_card.body.setText(f"Nginx {version} · {'运行中' if nrunning else '未运行'}")
            self.nginx_card.set_badge(
                "运行中" if nrunning else "未运行", "green" if nrunning else "gray"
            )
            self.nginx_card.set_dot("green" if nrunning else "gray", "Nginx 进程状态")
            self.nginx_toggle.setVisible(True)
            self._sync_toggle_btn(nrunning)

            info = self._row()
            info_line = self._h(QLabel("版本架构"), QLabel(f"Nginx {version} (Windows x64)"))
            info_line.addStretch(1)
            ports = sorted({str(s.get("port")) for s in sites if s.get("port")})
            for p in ports[:4]:
                info_line.addWidget(mono_chip(p))
            info.setLayout(info_line)
            self.nginx_card.add_row(info)

            # 主进程 PID / 运行时长 / 内存：读真实 pid 文件 + Windows 进程信息
            proc = self._nginx_process(ngr)
            proc_row = self._row()
            proc_line = self._h(
                QLabel(f"已注册 {len(sites)} 个 vHost"),
                QLabel(f"Master PID: {proc['pid']}" if proc else "Master PID: —"),
            )
            proc_line.addStretch(1)
            if proc:
                proc_line.addWidget(QLabel(f"已运行 {system_metrics.human_uptime(proc['uptime'])}"))
                if proc.get("memory_mb") is not None:
                    proc_line.addWidget(QLabel(f"内存 {proc['memory_mb']:.1f} MB"))
            proc_row.setLayout(proc_line)
            self.nginx_card.add_row(proc_row)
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
        for ip, host in entries[:3]:
            row = self._row()
            line = self._h(QLabel(f"{ip} → {host}"), badge("已生效", "green"))
            line.addStretch(1)
            row.setLayout(line)
            self.hosts_card.add_row(row)
        self.hosts_card.body.setText(f"{len(entries)} 条记录 · 由本工具标记段维护")
        self.hosts_card.set_badge(f"{len(entries)} 条记录", "gray")

        # ---- 日志卡（底部窄条）----
        n_logs = len(nginx_logs()) + (len(php_logs(active)) if active else 0)
        n_events = len(events.history())
        self.log_card.body.setText(f"{n_logs} 个日志文件 · 最近事件 {n_events} 条")
        self.log_card.set_badge(f"{n_logs} 个文件", "gray")

    @staticmethod
    def _nginx_process(nginx) -> dict | None:
        """从 nginx.pid 读主进程号，再取真实的运行时长/内存；取不到返回 None。"""
        try:
            pid_path = nginx.prefix / "logs" / "nginx.pid"
            pid = int(pid_path.read_text(encoding="utf-8", errors="replace").strip())
        except (OSError, ValueError, AttributeError):
            return None
        return system_metrics.process_info(pid)

    def _sync_toggle_btn(self, running: bool) -> None:
        """按 Nginx 运行状态切换启停按钮文案与样式（稿面：停止为红色填充）。"""
        self.nginx_toggle.setText("停止" if running else "启动")
        self.nginx_toggle.setProperty("role", "danger-filled" if running else "primary")
        restyle(self.nginx_toggle)


class QPushButtonLink(QLabel):
    """看起来像链接按钮的 QLabel（卡片行/footer 的轻量动作）。

    刻意不继承 QPushButton：卡片里的行内小动作不应被当成页面主操作，
    也不会被「收集所有主按钮」的逻辑误触。
    """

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
