"""首页 / 控制台概览：顶部命令条 + 一键编排 + Bento 富信息卡片。

对齐 Stitch 导出的 index 稿：2 列卡片网格、每卡状态徽标 + 内容行 + footer 操作、
标题栏右侧一键启动服务 / 一键重启 / 刷新。稿面里的 CPU 4.2%、MEM 1.1GB、
PID 12480 等示意值一律换成 core.system_metrics 的真实采集，取不到就隐藏，
绝不回填假数据。卡片点击仍跳到对应页签。
"""

from __future__ import annotations

import os
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core import events, firewall, i18n, system_metrics
from core.ini_editor import IniEditor
from core.log_manager import nginx_logs, php_logs
from gui.busy import BusyPageMixin
from gui.ui import (
    Card,
    PageHeader,
    badge,
    banner,
    dot,
    mono_chip,
    primary,
    restyle,
    row_card,
    section_title,
)


def _short_when(value: str) -> str:
    """「YYYY-MM-DD HH:MM:SS」→「MM-DD HH:MM」，卡片行里不占太多宽度。"""
    text = str(value or "")
    return text[5:16] if len(text) >= 16 else text


class HomePage(BusyPageMixin, QWidget):
    # 点卡片请求跳转，携带目标页 widget；主窗口负责切页签
    navigate = pyqtSignal(object)

    def __init__(self, site_page, php_page, nginx_page, hosts_page, log_page) -> None:
        super().__init__()
        self.site_page = site_page
        self.php_page = php_page
        self.nginx_page = nginx_page
        self.hosts_page = hosts_page
        self.log_page = log_page
        self.watchdog = None

        # --- 标题栏：稿面「控制台概览」+ DAEMON ACTIVE + 三个全局操作 ---
        self.header = PageHeader(i18n.tr("home.title"), i18n.tr("home.subtitle"))
        self.header.add_tag("DAEMON ACTIVE")
        self.start_all_btn = primary(i18n.tr("home.start_all"), i18n.tr("home.start_all_tip"))
        self.start_all_btn.clicked.connect(self._on_start_all)
        self.restart_all_btn = QPushButton(i18n.tr("home.restart_all"))
        self.restart_all_btn.setToolTip(i18n.tr("home.restart_all_tip"))
        self.restart_all_btn.clicked.connect(self._on_restart_all)
        self.refresh_btn = QPushButton(i18n.tr("common.refresh"))
        self.refresh_btn.setMinimumWidth(60)
        self.refresh_btn.setToolTip(i18n.tr("home.refresh_tip"))
        self.refresh_btn.clicked.connect(self._on_refresh)
        self.header.add_actions([self.start_all_btn, self.restart_all_btn, self.refresh_btn])

        # --- 顶部命令条（稿面 WORKSPACE / LOCAL-DEV-STACK） ---
        self.command_bar = self._build_command_bar()

        # --- 五张富信息卡片（日志卡作为底部窄条跨两列） ---
        self.site_card = self._make_card(i18n.tr("home.card.sites"), site_page)
        self.php_card = self._make_card(i18n.tr("home.card.php"), php_page)
        self.nginx_card = self._make_card(i18n.tr("home.card.nginx"), nginx_page)
        self.hosts_card = self._make_card(i18n.tr("home.card.hosts"), hosts_page)
        self.log_card = self._make_card(i18n.tr("home.card.logs"), log_page, compact=True)

        # 站点卡：卡片右上「重载配置 / 新增站点…」；footer 用链接式按钮（不抢主操作）
        self._site_reload_btn = QPushButton(i18n.tr("common.reload_conf"))
        self._site_reload_btn.clicked.connect(self._on_reload_clicked)
        self.site_card.add_action(self._site_reload_btn)
        self.add_site_btn = primary(i18n.tr("home.add_site"))
        self.add_site_btn.clicked.connect(self._add_site)
        self.site_card.add_action(self.add_site_btn)
        self.site_card.add_footer_stretch()
        self._open_sites_link = QPushButtonLink(i18n.tr("home.open_sites"))
        self._open_sites_link.clicked.connect(lambda: self.navigate.emit(self.site_page))
        self.site_card.add_footer(self._open_sites_link)

        # Nginx 卡：启停共用一个按钮，按状态切换
        self.nginx_toggle = primary(i18n.tr("common.start"))
        self.nginx_toggle.clicked.connect(self._on_toggle_nginx)
        self.nginx_card.add_action(self.nginx_toggle)
        self._nginx_reload_btn = QPushButton(i18n.tr("common.reload_conf"))
        self._nginx_reload_btn.clicked.connect(self._on_reload_clicked)
        self.nginx_card.add_footer_stretch()
        self.nginx_card.add_footer(self._nginx_reload_btn)
        self._open_nginx_link = QPushButtonLink(i18n.tr("home.open_nginx"))
        self._open_nginx_link.clicked.connect(lambda: self.navigate.emit(self.nginx_page))
        self.nginx_card.add_footer(self._open_nginx_link)

        # PHP 卡 footer：查看版本列表 / 安装新版本
        self._php_list_btn = QPushButton(i18n.tr("home.php_list"))
        self._php_list_btn.clicked.connect(lambda: self.navigate.emit(self.php_page))
        self._php_install_btn = primary(i18n.tr("home.php_install"))
        self._php_install_btn.clicked.connect(lambda: self.navigate.emit(self.php_page))
        self._php_footer_lbl = section_title(i18n.tr("home.php_ini_active"))
        self.php_card.add_footer(self._php_footer_lbl)
        self.php_card.add_footer_stretch()
        self.php_card.add_footer(self._php_list_btn)
        self.php_card.add_footer(self._php_install_btn)

        # Hosts 卡 footer：快速追加（跳到 Hosts 页并聚焦输入框）/ 打开 Hosts 页
        self._quick_add_btn = QPushButton(i18n.tr("home.hosts_quick_add"))
        self._quick_add_btn.clicked.connect(self._quick_add_host)
        self._hosts_open_btn = QPushButton(i18n.tr("home.hosts_open"))
        self._hosts_open_btn.clicked.connect(lambda: self.navigate.emit(self.hosts_page))
        self._hosts_footer_lbl = section_title(i18n.tr("home.hosts_loopback"))
        self.hosts_card.add_footer(self._hosts_footer_lbl)
        self.hosts_card.add_footer_stretch()
        self.hosts_card.add_footer(self._quick_add_btn)
        self.hosts_card.add_footer(self._hosts_open_btn)

        self.log_card.add_footer_stretch()
        self._open_logs_link = QPushButtonLink(i18n.tr("home.open_logs"))
        self._open_logs_link.clicked.connect(lambda: self.navigate.emit(self.log_page))
        self.log_card.add_footer(self._open_logs_link)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(14)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.addWidget(self.site_card, 0, 0)
        grid.addWidget(self.php_card, 0, 1)
        grid.addWidget(self.nginx_card, 1, 0)
        grid.addWidget(self.hosts_card, 1, 1)
        grid.addWidget(self.log_card, 2, 0, 1, 2)

        # --- 防火墙提示横幅（默认隐藏；主窗口检测到 nginx/php-cgi 未放行时点亮）---
        self.firewall_banner = banner(i18n.tr("firewall.banner.body"), "warning")
        self._fw_allow_btn = QPushButton(i18n.tr("firewall.btn.allow"))
        self._fw_allow_btn.clicked.connect(self._on_firewall_allow)
        banner_layout = self.firewall_banner.layout()
        if banner_layout is not None:
            banner_layout.addWidget(self._fw_allow_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        self.firewall_banner.setVisible(False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 14)
        layout.setSpacing(12)
        layout.addWidget(self.command_bar)
        layout.addWidget(self.header)
        layout.addWidget(self.firewall_banner)
        layout.addLayout(grid)
        layout.addStretch(1)

        # 命令条上的 CPU / MEM 每 2 秒采一次真实值（首次只有基准，显示 —）
        self._metrics_timer = QTimer(self)
        self._metrics_timer.setInterval(2000)
        self._metrics_timer.timeout.connect(self._update_metrics)
        self._metrics_timer.start()

        self.refresh()

    # ---------- 构造辅助 ----------

    @staticmethod
    def _label(text: str, role: str = "") -> QLabel:
        lbl = QLabel(text)
        if role:
            lbl.setProperty("role", role)
        return lbl

    def _build_command_bar(self) -> QFrame:
        bar = QFrame()
        bar.setProperty("rowCard", True)
        row = QHBoxLayout(bar)
        row.setContentsMargins(14, 7, 14, 7)
        row.setSpacing(10)
        row.addWidget(section_title("WORKSPACE / LOCAL-DEV-STACK"))
        row.addWidget(mono_chip(os.environ.get("COMPUTERNAME") or "LOCAL"))
        row.addStretch(1)
        self._svc_badge = badge(i18n.tr("home.svc_ready"), "green")
        self._cpu_label = self._label(i18n.tr("home.cpu_sampling"), "mono-muted")
        self._mem_label = self._label("MEM —", "mono-muted")
        row.addWidget(self._svc_badge)
        row.addWidget(self._cpu_label)
        row.addWidget(self._mem_label)
        return bar

    def _make_card(self, title: str, target: QWidget, *, compact: bool = False) -> Card:
        card = Card(title, compact=compact)
        card.clicked.connect(lambda: self.navigate.emit(target))
        return card

    def _row(self) -> QFrame:
        return row_card()

    @staticmethod
    def _h(*widgets, stretch_after: int | None = None) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(12, 7, 12, 7)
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

    def _open_site_link(self, name: str) -> None:
        """首页站点行的 ↗：走站点页统一打开并记为最近使用，随后刷新卡片顺序。"""
        self.site_page.open_site_by_name(name)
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

    def retranslate(self) -> None:
        self.header.title.setText(i18n.tr("home.title"))
        self.header.set_subtitle(i18n.tr("home.subtitle"))
        self.start_all_btn.setText(i18n.tr("home.start_all"))
        self.start_all_btn.setToolTip(i18n.tr("home.start_all_tip"))
        self.restart_all_btn.setText(i18n.tr("home.restart_all"))
        self.restart_all_btn.setToolTip(i18n.tr("home.restart_all_tip"))
        self.refresh_btn.setText(i18n.tr("common.refresh"))
        self.refresh_btn.setToolTip(i18n.tr("home.refresh_tip"))
        self.site_card.title_label.setText(i18n.tr("home.card.sites"))
        self.php_card.title_label.setText(i18n.tr("home.card.php"))
        self.nginx_card.title_label.setText(i18n.tr("home.card.nginx"))
        self.hosts_card.title_label.setText(i18n.tr("home.card.hosts"))
        self.log_card.title_label.setText(i18n.tr("home.card.logs"))
        self._site_reload_btn.setText(i18n.tr("common.reload_conf"))
        self.add_site_btn.setText(i18n.tr("home.add_site"))
        self._open_sites_link.setText(i18n.tr("home.open_sites"))
        self._nginx_reload_btn.setText(i18n.tr("common.reload_conf"))
        self._open_nginx_link.setText(i18n.tr("home.open_nginx"))
        self._php_list_btn.setText(i18n.tr("home.php_list"))
        self._php_install_btn.setText(i18n.tr("home.php_install"))
        self._php_footer_lbl.setText(i18n.tr("home.php_ini_active"))
        self._quick_add_btn.setText(i18n.tr("home.hosts_quick_add"))
        self._hosts_open_btn.setText(i18n.tr("home.hosts_open"))
        self._hosts_footer_lbl.setText(i18n.tr("home.hosts_loopback"))
        self._open_logs_link.setText(i18n.tr("home.open_logs"))
        self._fw_allow_btn.setText(i18n.tr("firewall.btn.allow"))
        for lbl in self.firewall_banner.findChildren(QLabel):
            if lbl.property("bannerText"):
                lbl.setText(i18n.tr("firewall.banner.body"))
        self.refresh()

    # ---------- 防火墙放行（只读检测 + 用户点按钮才写规则） ----------

    def firewall_targets(self) -> list[Path]:
        """本工具会启动的可执行文件：nginx.exe 与各版本 php-cgi.exe。"""
        exes: list[Path] = []
        try:
            nginx_exe = self.site_page.nginx.exe()
        except Exception:  # noqa: BLE001
            nginx_exe = None
        if nginx_exe:
            exes.append(Path(nginx_exe))
        try:
            for version in self.php_page.mgr.installed():
                cgi = self.php_page.mgr.cgi_exe(version)
                if cgi:
                    exes.append(Path(cgi))
        except Exception:  # noqa: BLE001
            pass
        seen: set[str] = set()
        unique: list[Path] = []
        for exe in exes:
            key = str(exe).lower()
            if key in seen:
                continue
            seen.add(key)
            unique.append(exe)
        return unique

    def set_firewall_notice(self, needed: bool) -> None:
        self.firewall_banner.setVisible(bool(needed))

    def _on_firewall_allow(self) -> None:
        self.busy_run(
            i18n.tr("busy.firewall"),
            self._work_firewall_allow,
            apply=self._apply_firewall_allow,
            buttons=(self._fw_allow_btn,),
            detail="netsh advfirewall",
        )

    def _work_firewall_allow(self) -> list[tuple[bool, str]]:
        """线程安全：先直接添加；非管理员时弹一次 UAC 提权批量添加。"""
        targets = self.firewall_targets()
        results: list[tuple[bool, str]] = []
        pending: list[int] = []
        for exe in targets:
            ok, status = firewall.add_allow_rule(exe)
            results.append((ok, status))
            if not ok and status == "need-admin":
                pending.append(len(results) - 1)
        if pending:
            ok, status = firewall.add_allow_rules_uac(
                [targets[i] for i in pending]
            )
            for idx in pending:
                results[idx] = (True, "added") if ok else (False, status)
        return results

    def _apply_firewall_allow(self, payload: object) -> None:
        results = payload if isinstance(payload, list) else []
        added = sum(1 for ok, status in results if ok and status == "added")
        cancelled = any(status == "cancelled" for _ok, status in results)
        need_admin = any(status == "need-admin" for _ok, status in results)
        failed = [status for ok, status in results if not ok and str(status).startswith("failed")]
        if added:
            msg = i18n.tr("firewall.msg.added", n=added)
        elif cancelled:
            msg = i18n.tr("firewall.msg.uac_cancelled")
        elif need_admin:
            msg = i18n.tr("firewall.msg.need_admin")
        elif failed:
            msg = i18n.tr("firewall.msg.failed", err=str(failed[0]).split(":", 1)[-1])
        elif results:
            msg = i18n.tr("firewall.msg.exists")
        else:
            msg = i18n.tr("firewall.msg.none")
        events.publish("SUCCESS" if added else "WARN", "firewall", msg)
        self._status(msg)
        # 还有没放行的就继续留着横幅
        self.set_firewall_notice(any(not ok for ok, _status in results))
        # 没有新增时明确给个弹窗反馈，避免点了「一键放行」像没反应
        if not added:
            title = i18n.tr("firewall.msg.title")
            if failed and not cancelled and not need_admin:
                QMessageBox.warning(self, title, msg)
            else:
                QMessageBox.information(self, title, msg)

    # ---------- 一键启动 / 一键重启（后台线程 + loading） ----------

    def _work_start_all(self) -> int:
        """线程安全：只碰进程与配置，返回对齐的 php-cgi 数量；Nginx 未装返回 -1。"""
        nginx, cgi = self.site_page.nginx, self.site_page.cgi
        if not nginx.installed():
            return -1
        if not nginx.running():
            nginx.start()
            events.publish("SUCCESS", "nginx", i18n.tr("site.msg.nginx_started"))
        started = cgi.sync_all()
        if self.watchdog is not None:
            self.watchdog.set_desired_running(True, reset=True)
        return len(started)

    def _apply_start_all(self, payload: object) -> None:
        count = int(payload) if isinstance(payload, int) else 0
        if count < 0:
            msg = i18n.tr("home.msg.nginx_missing_start")
            events.publish("WARN", "home", msg)
        else:
            msg = i18n.tr("home.msg.start_done", n=count)
            events.publish("SUCCESS", "home", msg)
        self._status(msg)
        self.refresh()

    def _fail_start_all(self, message: str) -> None:
        msg = i18n.tr("home.msg.start_fail", err=message)
        events.publish("ERROR", "home", msg)
        self._status(msg)
        self.refresh()

    def _start_all(self) -> None:
        """同步入口（内部调用 / 测试）：work + apply 连着跑。"""
        try:
            count = self._work_start_all()
        except Exception as exc:  # noqa: BLE001
            self._fail_start_all(str(exc))
            return
        self._apply_start_all(count)

    def _on_start_all(self) -> None:
        self.busy_run(
            i18n.tr("busy.start_all"),
            self._work_start_all,
            apply=self._apply_start_all,
            on_error=self._fail_start_all,
            buttons=(self.start_all_btn, self.restart_all_btn),
            detail=i18n.tr("busy.detail.stack"),
        )

    def _work_restart_all(self) -> int:
        """线程安全：重载 Nginx + 重启全部 php-cgi；Nginx 未装返回 -1。"""
        nginx, cgi = self.site_page.nginx, self.site_page.cgi
        if not nginx.installed():
            return -1
        nginx.reload()
        started = cgi.restart_all()
        if self.watchdog is not None:
            self.watchdog.set_desired_running(True, reset=True)
        return len(started)

    def restart_services(self) -> tuple[bool, str]:
        """重载 Nginx + 重启全部 FastCGI 后端；返回 (是否成功, 提示文案)。"""
        try:
            count = self._work_restart_all()
        except Exception as exc:  # noqa: BLE001
            msg = i18n.tr("home.msg.restart_fail", err=exc)
            events.publish("ERROR", "home", msg)
            self._status(msg)
            self.refresh()
            return False, msg
        if count < 0:
            msg = i18n.tr("home.msg.nginx_missing_restart")
            events.publish("WARN", "home", msg)
            self._status(msg)
            self.refresh()
            return False, msg
        msg = i18n.tr("home.msg.restart_done", n=count)
        events.publish("SUCCESS", "home", msg)
        self._status(msg)
        self.refresh()
        return True, msg

    def _restart_all(self) -> None:
        """同步入口（内部调用 / 测试）。"""
        self.restart_services()

    def _on_restart_all(self) -> None:
        self.busy_run(
            i18n.tr("busy.restart_all"),
            self._work_restart_all,
            apply=self._apply_restart_all,
            on_error=self._fail_restart_all,
            buttons=(self.start_all_btn, self.restart_all_btn),
            detail=i18n.tr("busy.detail.stack"),
        )

    def _apply_restart_all(self, payload: object) -> None:
        count = int(payload) if isinstance(payload, int) else 0
        if count < 0:
            msg = i18n.tr("home.msg.nginx_missing_restart")
            events.publish("WARN", "home", msg)
        else:
            msg = i18n.tr("home.msg.restart_done", n=count)
            events.publish("SUCCESS", "home", msg)
        self._status(msg)
        self.refresh()

    def _fail_restart_all(self, message: str) -> None:
        msg = i18n.tr("home.msg.restart_fail", err=message)
        events.publish("ERROR", "home", msg)
        self._status(msg)
        self.refresh()

    # ---------- 其余按钮槽（短任务：先画 loading 再执行） ----------

    def _on_toggle_nginx(self) -> None:
        running = self.site_page.nginx.running()
        self.busy_sync(
            i18n.tr("busy.nginx_stop" if running else "busy.nginx_start"),
            self._toggle_nginx,
            buttons=(self.nginx_toggle,),
        )

    def _on_reload_clicked(self) -> None:
        self.busy_sync(
            i18n.tr("busy.nginx_reload"),
            self._reload,
            buttons=(self._site_reload_btn, self._nginx_reload_btn),
        )

    def _on_use_version(self, version: str) -> None:
        self.busy_sync(
            i18n.tr("busy.php_switch"),
            lambda: self._use_version(version),
        )

    def _on_refresh(self) -> None:
        self.busy_sync(
            i18n.tr("busy.refresh"),
            self._do_refresh,
            buttons=(self.refresh_btn,),
            overlay=False,
        )

    def _do_refresh(self) -> None:
        events.publish("INFO", "home", i18n.tr("home.refresh_tip"))
        self.refresh()
        self._status(i18n.tr("home.msg.refreshed"))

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
        self._svc_badge.setText(i18n.tr("home.svc_ready" if ready else "home.svc_not_ready"))
        self._svc_badge.setProperty("kind", "green" if ready else "gray")
        restyle(self._svc_badge)

        # ---- 站点卡：只列最近使用的 3 个（用过的按最近使用，没用过的按创建时间）----
        self.site_card.clear_rows()
        try:
            recent_sites = self.site_page.sites.recent_sites(3)
        except AttributeError:  # 兼容只提供 list_sites 的桩
            recent_sites = sites[:3]
        for site in recent_sites:
            host = str(site.get("host", ""))
            port = site.get("port", "")
            name = str(site.get("name", ""))
            row = self._row()
            line = self._h(
                dot("green" if running else "gray"),
                self._label(host, "mono"),
                self._label(i18n.tr("home.site_meta", php=site.get("php", "?"), port=port), "muted"),
            )
            used_at = str(site.get("last_used_at") or "")
            if used_at:
                line.addWidget(
                    self._label(i18n.tr("home.site_last_used", when=_short_when(used_at)), "mono-muted")
                )
            line.addStretch(1)
            line.addWidget(
                badge(
                    i18n.tr("common.running" if running else "common.stopped"),
                    "green" if running else "gray",
                )
            )
            open_link = QPushButtonLink("↗")
            open_link.setToolTip(i18n.tr("home.site_open_tip", host=host, port=port))
            open_link.clicked.connect(lambda _checked=False, n=name: self._open_site_link(n))
            line.addWidget(open_link)
            row.setLayout(line)
            self.site_card.add_row(row)
        self.site_card.body.setText(
            i18n.tr(
                "home.sites_body",
                n=len(sites),
                state=i18n.tr("common.running" if running else "common.not_running"),
                cgi=len(cgi_ports),
            )
        )
        self.site_card.set_badge(i18n.tr("home.sites_count", n=len(sites)), "blue")
        self.site_card.set_dot("green" if running else "gray", i18n.tr("status.nginx_tip"))

        # ---- PHP 卡 ----
        self.php_card.clear_rows()
        mgr = self.php_page.mgr
        installed = mgr.installed()
        active = mgr.active()
        active_text = active or i18n.tr("common.unselected")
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
        detail_line = self._h(self._label(f"PHP {active_text} (CLI / FastCGI)", "strong"))
        detail_line.addStretch(1)
        detail_line.addWidget(
            badge(
                i18n.tr("home.opcache_on" if opcache else "home.opcache_off"),
                "green" if opcache else "gray",
            )
        )
        detail_line.addWidget(
            badge(
                i18n.tr("home.xdebug_on" if xdebug else "home.xdebug_off"),
                "green" if xdebug else "gray",
            )
        )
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
                self._label("✓" if is_active else "○", "mono" if is_active else "muted"),
                self._label(version, "mono"),
                badge(
                    i18n.tr("home.php_current_use" if is_active else "common.installed"),
                    "blue" if is_active else "gray",
                ),
            )
            line.addStretch(1)
            cgi = cgi_ports.get(version)
            if cgi:
                line.addWidget(mono_chip(f":{cgi}"))
            if not is_active:
                switch_btn = QPushButtonLink(i18n.tr("home.php_switch_to", version=version))
                switch_btn.clicked.connect(
                    lambda _checked=False, v=version: self._on_use_version(v)
                )
                line.addWidget(switch_btn)
            row.setLayout(line)
            self.php_card.add_row(row)
        self.php_card.body.setText(i18n.tr("home.php_body", active=active_text, n=len(installed)))
        self.php_card.set_badge(
            i18n.tr("home.php_badge", active=active_text),
            "blue" if active else "gray",
        )
        self.php_card.set_dot("green" if active else "yellow", i18n.tr("home.php_ready_tip"))

        # ---- Nginx 卡 ----
        ngr = self.nginx_page.mgr
        self.nginx_card.clear_rows()
        if ngr.installed():
            nrunning = ngr.running()
            version = ngr.version() or i18n.tr("common.unknown_version")
            state_str = i18n.tr("common.running" if nrunning else "common.not_running")
            self.nginx_card.body.setText(
                i18n.tr("home.nginx_body", version=version, state=state_str)
            )
            self.nginx_card.set_badge(state_str, "green" if nrunning else "gray")
            self.nginx_card.set_dot("green" if nrunning else "gray", i18n.tr("home.nginx_proc_tip"))
            self.nginx_toggle.setVisible(True)
            self._sync_toggle_btn(nrunning)

            info = self._row()
            info_line = self._h(
                self._label(i18n.tr("home.nginx_arch"), "muted"),
                self._label(f"Nginx {version} (Windows x64)", "strong"),
            )
            info_line.addStretch(1)
            ports = sorted({str(s.get("port")) for s in sites if s.get("port")})
            for p in ports[:4]:
                info_line.addWidget(mono_chip(p))
            info.setLayout(info_line)
            self.nginx_card.add_row(info)

            # 主进程 PID / 运行时长 / 内存：读真实 pid 文件 + Windows 进程信息
            proc = self._nginx_process(ngr) if nrunning else None
            proc_row = self._row()
            pid_text = f"Master PID: {proc['pid']}" if proc else "Master PID: —"
            proc_line = self._h(
                self._label(i18n.tr("home.nginx_vhost_pid", n=len(sites), pid=pid_text), "mono-muted"),
            )
            proc_line.addStretch(1)
            if proc:
                right_parts = [
                    i18n.tr("home.nginx_uptime", uptime=system_metrics.human_uptime(proc["uptime"]))
                ]
                if proc.get("memory_mb") is not None:
                    right_parts.append(i18n.tr("home.nginx_mem", mem=proc["memory_mb"]))
                proc_line.addWidget(self._label("  ·  ".join(right_parts), "mono-muted"))
            proc_row.setLayout(proc_line)
            self.nginx_card.add_row(proc_row)
        else:
            self.nginx_card.body.setText(i18n.tr("home.nginx_uninstalled"))
            self.nginx_card.set_badge(i18n.tr("common.not_installed"), "yellow")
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
            line = self._h(self._label(f"{ip} → {host}", "mono"))
            line.addStretch(1)
            line.addWidget(badge(i18n.tr("common.active"), "green"))
            row.setLayout(line)
            self.hosts_card.add_row(row)
        self.hosts_card.body.setText(i18n.tr("home.hosts_body", n=len(entries)))
        self.hosts_card.set_badge(i18n.tr("home.hosts_badge", n=len(entries)), "gray")

        # ---- 日志卡（底部窄条）----
        n_logs = len(nginx_logs()) + (len(php_logs(active)) if active else 0)
        n_events = len(events.history())
        self.log_card.body.setText(i18n.tr("home.logs_body", n=n_logs, events=n_events))
        self.log_card.set_badge(i18n.tr("home.logs_badge", n=n_logs), "gray")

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
        self.nginx_toggle.setText(i18n.tr("common.stop" if running else "common.start"))
        self.nginx_toggle.setProperty("role", "danger-filled" if running else "primary")
        restyle(self.nginx_toggle)


class QPushButtonLink(QLabel):
    """看起来像链接按钮的 QLabel（卡片行/footer 的轻量动作）。

    刻意不继承 QPushButton：卡片里的行内小动作不应被当成页面主操作，
    也不会被「收集所有主按钮」的逻辑误触。
    """

    clicked = pyqtSignal()

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.setObjectName("linkAction")
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)
