"""岚栈 LanStack — Windows PHP / Nginx 管理器主窗口。"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

if not getattr(sys, "frozen", False):  # 打包后的 exe 不需要 sys.path 处理
    ROOT = Path(__file__).resolve().parent.parent
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

if __name__ == "__main__" and "--mcp" in sys.argv:
    # 直接运行脚本或打包 exe 时提前走 stdio MCP 分支，避免无谓加载整个 PyQt6
    from core.mcp_server import serve

    serve()
    sys.exit(0)

if __name__ == "__main__" and "--mcp-http" in sys.argv:
    # Streamable HTTP MCP 模式（不加载 PyQt6）
    from core.mcp_http import parse_http_cli_args, serve_http

    _h, _p, _tok = parse_http_cli_args(sys.argv[1:])
    serve_http(_h, _p, token=_tok)
    sys.exit(0)

from PyQt6.QtCore import QEvent, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QIcon
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QPushButton,
    QStatusBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core import events, firewall, i18n, updater
from core.service_watchdog import ServiceWatchdog
from core.single_instance import SingleInstance
from core.version import APP_VERSION
from gui import tray as tray_prefs
from gui.appearance import apply_appearance
from gui.hosts_page import HostsPage
from gui.home_page import HomePage
from gui.ini_page import IniPage
from gui.log_page import LogPage
from gui.nginx_page import NginxPage
from gui.php_page import PhpPage
from gui.settings_page import SettingsPage
from gui.site_page import SitePage
from gui.tray import TrayIcon
from gui.ui import dot, restyle


class MainWindow(QMainWindow):
    _watchdog_events = pyqtSignal(object)
    _tray_restart_done = pyqtSignal(bool, str)
    _firewall_missing = pyqtSignal(list)

    # 启动静默期：窗口刚显示的这些秒内不弹托盘气泡，避免「一开就一堆小弹窗」
    QUIET_SECONDS = 20.0
    # 同一条通知在这个时间窗内不重复弹
    NOTIFY_DEDUPE_SECONDS = 60.0
    # 切回首页时防火墙放行状态的重查间隔
    FIREWALL_RECHECK_SECONDS = 15.0

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("岚栈 LanStack — Windows PHP / Nginx 管理器")
        self.resize(1080, 720)
        self._app_icon = QIcon()
        self._set_app_icon()
        self._quitting = False
        self._tray_hint_shown = False
        self._tray: TrayIcon | None = None
        self._shown_at = time.monotonic()
        self._notify_seen: dict[str, float] = {}

        self.php_page = PhpPage()
        self.site_page = SitePage(self.php_page.mgr)
        self.ini_page = IniPage(self.php_page.mgr)
        self.nginx_page = NginxPage()
        self.hosts_page = HostsPage()
        self.log_page = LogPage()
        self.settings_page = SettingsPage()
        # 首页要引用各页取状态，最后构造
        self.home_page = HomePage(
            self.site_page, self.php_page, self.nginx_page, self.hosts_page, self.log_page
        )

        tabs = QTabWidget()
        tabs.setObjectName("mainTabs")
        self.tabs = tabs
        tabs.addTab(self.home_page, "首页")
        tabs.addTab(self.site_page, "站点")
        tabs.addTab(self.php_page, "PHP")
        tabs.addTab(self.ini_page, "php.ini")
        tabs.addTab(self.nginx_page, "Nginx")
        tabs.addTab(self.hosts_page, "Hosts")
        tabs.addTab(self.log_page, "日志")
        tabs.addTab(self.settings_page, "设置")
        # php.ini 页不直接显示，从 PHP 列表点「查看配置」进入
        tabs.setTabVisible(self._index_of(tabs, self.ini_page), False)
        tabs.currentChanged.connect(self._on_tab)
        # 设置页「退出」是真退出（绕过关闭最小化到托盘）
        self.settings_page.quit_requested.connect(self.quit_app)
        self.settings_page.imported.connect(self._on_imported)
        self.settings_page.language_changed.connect(self._apply_language)
        self._apply_language(i18n.current_language())
        self.setCentralWidget(self._wrap_tabs(tabs))

        self.setStatusBar(QStatusBar())
        # 状态栏左右分区（设计稿）：左 PHP 版本（可点击切换）+ Nginx 状态点；右端口/回环信息
        sb = self.statusBar()
        self._sb_php = QPushButton("")
        self._sb_php.setObjectName("statusPhp")
        self._sb_php.setFlat(True)
        self._sb_php.setToolTip(i18n.tr("status.php_tip"))
        self._sb_php.clicked.connect(self._pick_php_version)
        self._sb_nginx_dot = dot("gray", i18n.tr("status.nginx_tip"))
        self._sb_nginx = QLabel("")
        sb_left = QWidget()
        left_row = QHBoxLayout(sb_left)
        left_row.setContentsMargins(0, 0, 0, 0)
        left_row.setSpacing(6)
        left_row.addWidget(self._sb_php)
        left_row.addWidget(self._sb_nginx_dot)
        left_row.addWidget(self._sb_nginx)
        sb.addWidget(sb_left)
        self._sb_right = QLabel("Localhost 127.0.0.1")
        self._sb_update = QPushButton("")
        self._sb_update.setObjectName("statusPhp")
        self._sb_update.setFlat(True)
        self._sb_update.setVisible(False)
        self._sb_update.setToolTip(i18n.tr("status.update_tip"))
        self._sb_update.clicked.connect(self.settings_page.open_update_dialog)
        self._update_sb_state: tuple[str, str] = ("idle", APP_VERSION)
        sb.addPermanentWidget(self._sb_update)
        sb.addPermanentWidget(self._sb_right)

        self.settings_page.update_state_changed.connect(self._on_update_state)
        self.settings_page.startup_update_found.connect(self._on_startup_update_found)
        self.settings_page.startup_update_downloaded.connect(self._on_startup_update_downloaded)
        self.php_page.changed.connect(self._sync)
        self.php_page.changed.connect(self.home_page.refresh)
        # 端口改动会重写站点片段与 upstream，相关页签要立刻重绘
        self.php_page.port_changed.connect(self._on_php_port_changed)
        # 首页点卡片 -> 跳到对应页签
        self.home_page.navigate.connect(self._goto_page)
        # Nginx 页 vHost 行「配置」-> 跳到站点页并选中该站点
        self.nginx_page.goto_site.connect(self._goto_site)
        # PHP 列表点「查看配置」-> 切到 php.ini 页
        self.php_page.view_ini_requested.connect(self.show_ini)
        # php.ini 页点「返回」-> 回到 PHP 列表
        self.ini_page.closed.connect(self.show_php)
        self._sync()
        # 状态栏唯一的刷新入口：各页启停 / 切换版本、甚至在工具外启动 Nginx，
        # 都会在 2 秒内反映到左下角；各页面不需要自己维护状态栏。
        self._status_timer = QTimer(self)
        self._status_timer.setInterval(2000)
        self._status_timer.timeout.connect(self._sync)
        self._status_timer.start()

        self._startup_update_scheduled = False
        self._startup_update_timer = QTimer(self)
        self._startup_update_timer.setSingleShot(True)
        self._startup_update_timer.setInterval(800)
        self._startup_update_timer.timeout.connect(self._on_startup_update_timer)
        self._setup_tray()

        # 服务守护（Watchdog）：后台每 4s 巡检期望运行的服务，崩溃后指数退避自动拉起
        self.watchdog = ServiceWatchdog(self.site_page.nginx, self.site_page.cgi)
        self.home_page.watchdog = self.watchdog
        self.nginx_page.watchdog = self.watchdog
        self._watchdog_busy = False
        self._tray_restart_busy = False
        self._watchdog_events.connect(self._on_watchdog_events)
        self._tray_restart_done.connect(self._on_tray_restart_done)
        self._firewall_missing.connect(self._on_firewall_missing)
        self._watchdog_timer = QTimer(self)
        self._watchdog_timer.setInterval(4000)
        self._watchdog_timer.timeout.connect(self._run_watchdog_tick)
        self._watchdog_timer.start()
        self._firewall_checked_at = 0.0
        self._firewall_check_ready = True

    # ---------- 通知出口：启动静默 + 去重 ----------

    def _notify(
        self,
        title: str,
        body: str,
        msecs: int = 5000,
        *,
        key: str | None = None,
        startup: bool = False,
    ) -> bool:
        """托盘气泡的唯一出口。

        - ``startup=True``（启动阶段自己产生的通知：上次更新结果、守护熔断）在静默期内不弹；
        - 用户主动触发的通知（托盘重启、收起提示）不受静默期影响；
        - 同一条内容 60 秒内不重复弹。

        被抑制的通知不会丢，内容仍进事件流与状态栏，只是不再打断用户。
        """
        now = time.monotonic()
        if startup and now - self._shown_at < self.QUIET_SECONDS:
            self._suppressed_notify(title, body)
            return False
        dedupe_key = key or f"{title}|{body}"
        last = self._notify_seen.get(dedupe_key)
        if last is not None and now - last < self.NOTIFY_DEDUPE_SECONDS:
            self._suppressed_notify(title, body)
            return False
        if self._tray is None:
            self._suppressed_notify(title, body)
            return False
        self._notify_seen[dedupe_key] = now
        self._tray.show_message(title, body, msecs)
        return True

    def _suppressed_notify(self, title: str, body: str) -> None:
        text = f"{title}：{body}".replace("\n", " ")
        events.publish("INFO", "app", text)
        self.statusBar().showMessage(text, 8000)

    # ---------- 防火墙预检（只读，不改系统） ----------

    def _check_firewall_async(self) -> None:
        """后台检测 nginx/php-cgi 是否已有放行规则；缺规则才点亮首页横幅。"""
        self._firewall_checked_at = time.monotonic()

        def _work() -> None:
            try:
                targets = self.home_page.firewall_targets()
                missing = [str(p) for p in firewall.missing_targets(targets)]
            except Exception:  # noqa: BLE001 — 检测失败就不打扰用户
                missing = []
            try:
                self._firewall_missing.emit(missing)
            except RuntimeError:  # 窗口已销毁，后台线程收尾时丢弃结果
                pass

        threading.Thread(target=_work, name="lanstack-firewall", daemon=True).start()

    def _check_firewall_throttled(self) -> None:
        """切回首页时按节流间隔重查一次（系统弹窗点了允许后横幅能自动收起）。"""
        if not getattr(self, "_firewall_check_ready", False):
            return
        if not self.isVisible():
            return
        if time.monotonic() - getattr(self, "_firewall_checked_at", 0.0) < self.FIREWALL_RECHECK_SECONDS:
            return
        self._check_firewall_async()

    def _on_firewall_missing(self, missing: list) -> None:
        if not missing:
            self.home_page.set_firewall_notice(False)
            return
        self.home_page.set_firewall_notice(True)
        names = "、".join(sorted({Path(str(p)).name for p in missing}))
        events.publish("WARN", "firewall", i18n.tr("firewall.event.missing", name=names))

    def _on_startup_update_timer(self) -> None:
        # 先处理上次自更新的遗留结果（失败走状态栏/托盘提示，不弹窗），再做常规检查更新
        self._report_pending_update_result()
        self._maybe_check_updates_on_startup()
        self._check_firewall_async()

        events.publish("SYSTEM", "app", "岚栈 LanStack 已就绪 · 全局状态已同步")

    @staticmethod
    def _index_of(tabs: QTabWidget, widget) -> int:
        for i in range(tabs.count()):
            if tabs.widget(i) is widget:
                return i
        return -1

    def _wrap_tabs(self, tabs: QTabWidget) -> QWidget:
        """页签条底色容器：铺满整行（QTabBar 本身只有页签那么宽，铺不出整行）。"""
        strip = QWidget()
        strip.setObjectName("tabStrip")
        strip_layout = QVBoxLayout(strip)
        strip_layout.setContentsMargins(0, 0, 0, 0)
        strip_layout.setSpacing(0)
        strip_layout.addWidget(tabs)
        return strip

    def show_ini(self, version: str) -> None:
        """打开 php.ini 配置页并定位到指定版本。"""
        idx = self._index_of(self.tabs, self.ini_page)
        if idx < 0:
            return
        self.tabs.setCurrentIndex(idx)
        self.ini_page.show_version(version)

    def show_php(self) -> None:
        """回到 PHP 列表页。"""
        idx = self._index_of(self.tabs, self.php_page)
        if idx >= 0:
            self.tabs.setCurrentIndex(idx)

    def _goto_page(self, widget) -> None:
        """首页卡片跳转：切到目标页签（触发 _on_tab 让目标页自己刷新）。"""
        idx = self._index_of(self.tabs, widget)
        if idx >= 0:
            self.tabs.setCurrentIndex(idx)

    def _goto_site(self, name: str) -> None:
        """Nginx 页「配置」：切到站点页后按站点名选中对应行。"""
        idx = self._index_of(self.tabs, self.site_page)
        if idx >= 0:
            self.tabs.setCurrentIndex(idx)  # 切页签会触发站点页 refresh
        table = self.site_page.table
        for row in range(table.rowCount()):
            item = table.item(row, 0)
            if item is not None and item.text() == name:
                table.selectRow(row)
                break

    def _set_app_icon(self) -> None:
        """窗口、任务栏与托盘图标：打包用资源内 icon，源码运行用 assets/icon.ico。"""
        if getattr(sys, "frozen", False):
            icon_path = Path(sys._MEIPASS) / "icon.ico"
        else:
            icon_path = ROOT / "assets" / "icon.ico"
        if icon_path.exists():
            self._app_icon = QIcon(str(icon_path))
            self.setWindowIcon(self._app_icon)

    # ---------- 系统托盘 ----------

    def _setup_tray(self) -> None:
        """创建右下角托盘图标：左键/双击打开界面，右键菜单打开界面、重启服务、退出。"""
        if not TrayIcon.is_available():
            return
        tray = TrayIcon(self._app_icon, self)
        tray.open_requested.connect(self._show_from_tray)
        tray.restart_requested.connect(self._restart_services_from_tray)
        tray.quit_requested.connect(self.quit_app)
        tray.message_clicked.connect(self._show_from_tray)
        tray.show()
        self._tray = tray

    def _should_minimize_to_tray(self) -> bool:
        return (
            not self._quitting
            and self._tray is not None
            and self._tray.isVisible()
            and tray_prefs.minimize_to_tray_enabled()
        )

    def _show_from_tray(self) -> None:
        """从托盘恢复主窗口并置前。"""
        state = self.windowState()
        state &= ~Qt.WindowState.WindowMinimized
        state |= Qt.WindowState.WindowActive
        self.setWindowState(state)
        self.show()
        self.raise_()
        self.activateWindow()

    def _hide_to_tray(self, *, notify: bool = False) -> None:
        """隐藏主窗口到托盘（进程与本地服务继续运行）。"""
        if self._quitting:
            return
        self.hide()
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        if notify and self._tray is not None and not self._tray_hint_shown:
            self._tray_hint_shown = True
            self._notify(
                i18n.tr("tray.app_name"),
                i18n.tr("tray.hint_minimized"),
                key="tray-hint",
            )

    def _hide_minimized_to_tray(self) -> None:
        # 延迟到事件循环下一拍：等系统最小化动画结束再隐藏，避免闪一下
        if self._should_minimize_to_tray() and self.isMinimized():
            self._hide_to_tray(notify=True)

    def _run_watchdog_tick(self) -> None:
        if self._quitting or self._watchdog_busy or not self.watchdog.desired_running:
            return
        self._watchdog_busy = True

        def _work() -> None:
            try:
                evts = self.watchdog.check_once()
                if evts:
                    self._watchdog_events.emit(evts)
            finally:
                self._watchdog_busy = False

        threading.Thread(target=_work, name="lanstack-watchdog", daemon=True).start()

    def _on_watchdog_events(self, evts) -> None:
        for ev in evts:
            events.publish(ev.level, "watchdog", ev.message)
            if ev.tripped:
                self._notify(
                    i18n.tr("tray.app_name"),
                    ev.message,
                    8000,
                    key=f"watchdog:{ev.message}",
                    startup=True,
                )
        self._sync()
        self.home_page.refresh()

    def _restart_services_from_tray(self) -> None:
        """托盘右键「重启服务」：后台线程执行重载 Nginx + 重启 php-cgi，不阻塞托盘菜单。"""
        if self._tray_restart_busy:
            return
        self._tray_restart_busy = True
        nginx, cgi = self.site_page.nginx, self.site_page.cgi

        def _work() -> None:
            try:
                if not nginx.installed():
                    msg = i18n.tr("home.msg.nginx_missing_restart")
                    self._tray_restart_done.emit(False, msg)
                    return
                nginx.reload()
                started = cgi.restart_all()
                self.watchdog.set_desired_running(True, reset=True)
                msg = i18n.tr("home.msg.restart_done", n=len(started))
                self._tray_restart_done.emit(True, msg)
            except Exception as exc:  # noqa: BLE001
                msg = i18n.tr("home.msg.restart_fail", err=exc)
                self._tray_restart_done.emit(False, msg)

        threading.Thread(target=_work, name="lanstack-tray-restart", daemon=True).start()

    def _on_tray_restart_done(self, ok: bool, msg: str) -> None:
        self._tray_restart_busy = False
        events.publish("SUCCESS" if ok else "ERROR", "home", msg)
        self.statusBar().showMessage(msg, 6000)
        self.home_page.refresh()
        self._sync()
        self._notify(i18n.tr("tray.app_name"), msg, key=f"tray-restart:{msg}")

    def quit_app(self) -> None:
        """真正退出应用（设置页「退出」与托盘菜单「退出」共用）。"""
        self._quitting = True
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _set_theme(self, name: str) -> None:
        self.settings_page.set_theme(name)

    def _set_font_size(self, size: int) -> None:
        self.settings_page.set_font_size(size)

    def _apply_language(self, code: str | None = None) -> None:
        """按当前语言刷新窗口标题、主导航页签、各子页面与状态栏。"""
        lang = code or i18n.current_language()
        self.setWindowTitle(i18n.tr("app.window_title", lang))
        tab_keys = (
            (self.home_page, "tab.home"),
            (self.site_page, "tab.sites"),
            (self.php_page, "tab.php"),
            (self.ini_page, "tab.ini"),
            (self.nginx_page, "tab.nginx"),
            (self.hosts_page, "tab.hosts"),
            (self.log_page, "tab.logs"),
            (self.settings_page, "tab.settings"),
        )
        for widget, key in tab_keys:
            idx = self._index_of(self.tabs, widget)
            if idx >= 0:
                self.tabs.setTabText(idx, i18n.tr(key, lang))
            if hasattr(widget, "retranslate"):
                widget.retranslate()
        if hasattr(self, "_sb_php"):
            self._sb_php.setToolTip(i18n.tr("status.php_tip", lang))
            self._sb_nginx_dot.setToolTip(i18n.tr("status.nginx_tip", lang))
            if hasattr(self, "_sb_update"):
                self._sb_update.setToolTip(i18n.tr("status.update_tip", lang))
                self._on_update_state(*self._update_sb_state, lang=lang)
            if self._tray is not None:
                self._tray.retranslate(lang)
            self._sync()

    def _on_php_port_changed(self, version: str, port: int) -> None:
        """FastCGI 端口已换：刷新依赖 upstream 展示的页面与事件流。"""
        self.site_page.refresh()
        self.nginx_page.refresh()
        self.home_page.refresh()
        self._sync()

    def _on_imported(self) -> None:
        """导入配置完成后刷新全局外观与全部页面状态。"""
        apply_appearance(QApplication.instance())
        self._apply_language()
        self.php_page.refresh()
        self.site_page.refresh()
        self.nginx_page.refresh()
        self.hosts_page.refresh()
        self.ini_page.refresh()
        self.settings_page.refresh()
        self.home_page.refresh()
        self._sync()

    def _on_tab(self, index: int) -> None:
        self._sync()  # 切页签时也立刻校准一次状态栏
        widget = self.tabs.widget(index)
        if widget is self.home_page:
            self.home_page.refresh()
            self._check_firewall_throttled()
        elif widget is self.php_page:
            self.php_page.refresh()
        elif widget is self.site_page:
            self.site_page.refresh()
        elif widget is self.ini_page:
            self.ini_page.refresh()
        elif widget is self.nginx_page:
            self.nginx_page.refresh()
        elif widget is self.hosts_page:
            self.hosts_page.refresh()
        elif widget is self.log_page:
            self.log_page.rescan()
        elif widget is self.settings_page:
            self.settings_page.refresh()

    def _sync(self) -> None:
        """状态栏统一刷新：只在值变化时写控件，避免 2 秒轮询反复重绘。"""
        active = self.php_page.mgr.active() or i18n.tr("common.unselected")
        running = self.site_page.nginx.running()
        # 不用 ▾ / ▶ 等符号：中文字体里常缺字会显示成方框，直接用文字提示可点
        php_text = i18n.tr("status.php_fmt", version=active)
        if self._sb_php.text() != php_text:
            self._sb_php.setText(php_text)
        nginx_text = i18n.tr("status.nginx_running" if running else "status.nginx_stopped")
        if self._sb_nginx.text() != nginx_text:
            self._sb_nginx.setText(nginx_text)
        kind = "green" if running else "gray"
        if self._sb_nginx_dot.property("kind") != kind:
            self._sb_nginx_dot.setProperty("kind", kind)
            restyle(self._sb_nginx_dot)
        # 状态栏左侧已是常驻 widget；再调无 timeout 的 showMessage 会与它叠字，
        # 这里不再重复写。各页面的瞬态提示仍走 showMessage(text, 5000)。

    def _pick_php_version(self) -> None:
        """左下角 PHP 状态是可点的版本选择器：列出已安装版本，点击即切换。"""
        versions = self.php_page.mgr.installed()
        if not versions:
            return
        active = self.php_page.mgr.active()
        menu = QMenu(self)
        for version in versions:
            action = QAction(version, self, checkable=True)
            action.setChecked(version == active)
            action.setEnabled(version != active)
            action.triggered.connect(
                lambda _checked=False, v=version: self._switch_php(v)
            )
            menu.addAction(action)
        menu.popup(self._sb_php.mapToGlobal(self._sb_php.rect().topLeft()))

    def _switch_php(self, version: str) -> None:
        self.php_page.switch_to(version)  # 内部会 refresh + emit changed -> _sync

    def _maybe_check_updates_on_startup(self) -> None:
        if updater.load_update_settings().check_on_startup:
            self.settings_page.check_updates(background=True)

    def _report_pending_update_result(self) -> None:
        """启动时读取上次自更新助手的执行结果：失败只用状态栏 / 托盘气泡提示，不弹模态框。"""
        result = updater.take_last_update_result()
        if not result:
            return
        status = str(result.get("status") or "")
        version = str(result.get("version") or "")
        detail = str(result.get("detail") or "")
        if status == "success":
            events.publish("SUCCESS", "updater", f"上次应用内更新已完成：v{version}")
            return
        events.publish("ERROR", "updater", f"上次应用内更新未完成（{status}）：{detail or version}")
        if status == "timeout":
            body = i18n.tr("update.result.timeout_body", version=version, detail=detail)
        else:
            body = i18n.tr("update.result.failed_body", version=version, detail=detail)
        title = i18n.tr("update.result.failed_title")
        # 启动阶段不弹模态对话框打断用户：状态栏短暂提示 + 托盘气泡（静默期内只走状态栏/事件流）
        self.statusBar().showMessage(f"{title}：{body}".replace("\n", " "), 12000)
        self._notify(title, body, 8000, key="update-result", startup=True)

    def _on_update_state(self, state: str, version: str, *, lang: str | None = None) -> None:
        self._update_sb_state = (state, version)
        code = lang or i18n.current_language()
        if state == "found":
            self._sb_update.setText(i18n.tr("status.update_found", code, version=version))
            self._sb_update.setVisible(True)
        elif state == "downloading":
            self._sb_update.setText(i18n.tr("status.update_downloading", code, version=version))
            self._sb_update.setVisible(True)
        elif state == "ready":
            self._sb_update.setText(i18n.tr("status.update_ready", code, version=version))
            self._sb_update.setVisible(True)
        else:
            self._sb_update.setVisible(False)

    def _on_startup_update_found(self, release) -> None:
        """启动检查发现新版本：不弹模态框，状态栏提示按钮已可见，用户想更新时再点击。"""
        events.publish(
            "INFO",
            "updater",
            i18n.tr("update.event.found", version=release.version, current=APP_VERSION),
        )

    def _on_startup_update_downloaded(self, release) -> None:
        """启动阶段自动下载完成：同样不弹模态框，只在状态栏 / 事件流提示。"""
        events.publish(
            "SUCCESS",
            "updater",
            i18n.tr("update.event.ready", version=release.version),
        )

    def showEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        super().showEvent(event)
        if not self._startup_update_scheduled:
            self._startup_update_scheduled = True
            self._shown_at = time.monotonic()  # 静默期从窗口真正显示开始算
            self._startup_update_timer.start()

    def changeEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        # 点最小化按钮时收起到右下角托盘（设置页「最小化到托盘」开启且托盘可用）
        if (
            event.type() == QEvent.Type.WindowStateChange
            and self.isMinimized()
            and self._should_minimize_to_tray()
        ):
            QTimer.singleShot(0, self._hide_minimized_to_tray)
        super().changeEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        if self._should_minimize_to_tray():
            # 关闭窗口 = 收起到托盘继续跑服务；真正退出走设置页「退出」或托盘菜单「退出」
            event.ignore()
            self._hide_to_tray(notify=True)
            return
        self._quitting = True
        self._startup_update_timer.stop()
        self._watchdog_timer.stop()
        self._status_timer.stop()
        self.settings_page.shutdown_workers()
        if self._tray is not None:
            self._tray.hide()
        super().closeEvent(event)
        app = QApplication.instance()
        if app is not None:
            app.quit()


def main() -> None:
    if "--mcp" in sys.argv:
        # MCP Server 模式：打包后的 exe / 源码都可以以此作为 MCP 客户端的启动命令
        from core.mcp_server import serve

        serve()
        return
    if "--mcp-http" in sys.argv:
        from core.mcp_http import parse_http_cli_args, serve_http

        host, port, token = parse_http_cli_args(sys.argv[1:])
        serve_http(host, port, token=token)
        return
    if sys.platform == "win32" and not getattr(sys, "frozen", False):
        # 源码运行时任务栏默认显示 python.exe 的图标，
        # 设置独立 AppUserModelID 后才会用窗口自己的 icon.ico
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("zhhqiang3.lanstack")
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    # 单实例：已有实例在运行时只激活它的主窗口，本进程直接退出
    single = SingleInstance(parent=app)
    if not single.try_acquire():
        return
    apply_appearance(app)
    win = MainWindow()
    single.activated.connect(win._show_from_tray)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
