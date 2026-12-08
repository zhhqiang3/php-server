"""岚栈 LanStack — Windows PHP / Nginx 管理器主窗口。"""

from __future__ import annotations

import sys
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

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QStatusBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core import events, i18n, updater
from core.version import APP_VERSION
from gui.appearance import apply_appearance
from gui.hosts_page import HostsPage
from gui.home_page import HomePage
from gui.ini_page import IniPage
from gui.log_page import LogPage
from gui.nginx_page import NginxPage
from gui.php_page import PhpPage
from gui.settings_page import SettingsPage
from gui.site_page import SitePage
from gui.ui import dot, restyle


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("岚栈 LanStack — Windows PHP / Nginx 管理器")
        self.resize(1080, 720)
        self._set_app_icon()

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
        self.settings_page.quit_requested.connect(self.close)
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

    def _on_startup_update_timer(self) -> None:
        # 先处理上次自更新的遗留结果（失败要弹窗），再做常规检查更新
        self._report_pending_update_result()
        self._maybe_check_updates_on_startup()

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
        """窗口与任务栏图标：打包用资源内 icon，源码运行用 assets/icon.ico。"""
        from PyQt6.QtGui import QIcon

        if getattr(sys, "frozen", False):
            icon_path = Path(sys._MEIPASS) / "icon.ico"
        else:
            icon_path = ROOT / "assets" / "icon.ico"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))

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
        """启动时读取上次自更新助手的执行结果：失败弹窗告知，成功只记事件。"""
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
        QMessageBox.warning(self, i18n.tr("update.result.failed_title"), body)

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
        ans = QMessageBox.question(
            self,
            i18n.tr("update.prompt.found_title"),
            i18n.tr(
                "update.prompt.found_body",
                version=release.version,
                current=APP_VERSION,
            ),
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.settings_page.open_update_dialog()

    def _on_startup_update_downloaded(self, release) -> None:
        ans = QMessageBox.question(
            self,
            i18n.tr("update.prompt.ready_title"),
            i18n.tr("update.prompt.ready_body", version=release.version),
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.settings_page.open_update_dialog()

    def showEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        super().showEvent(event)
        if not self._startup_update_scheduled:
            self._startup_update_scheduled = True
            self._startup_update_timer.start()

    def closeEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        self._startup_update_timer.stop()
        self.settings_page.shutdown_workers()
        super().closeEvent(event)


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
    apply_appearance(app)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
