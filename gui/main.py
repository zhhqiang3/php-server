"""岚栈 LanStack — Windows PHP / Nginx 管理器主窗口。"""

from __future__ import annotations

import sys
from pathlib import Path

if not getattr(sys, "frozen", False):  # 打包后的 exe 不需要 sys.path 处理
    ROOT = Path(__file__).resolve().parent.parent
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QAction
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

from core import events
from gui.appearance import (
    FONT_SIZES,
    THEMES,
    apply_appearance,
    current_font_size,
    current_theme,
    save_appearance,
)
from gui.hosts_page import HostsPage
from gui.home_page import HomePage
from gui.ini_page import IniPage
from gui.log_page import LogPage
from gui.nginx_page import NginxPage
from gui.php_page import PhpPage
from gui.site_page import SitePage
from gui.ui import badge, dot, restyle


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
        # php.ini 页不直接显示，从 PHP 列表点「查看配置」进入
        tabs.setTabVisible(self._index_of(tabs, self.ini_page), False)
        tabs.currentChanged.connect(self._on_tab)
        self.setCentralWidget(self._wrap_with_topbar(tabs))

        self._build_menus()

        self.setStatusBar(QStatusBar())
        # 状态栏左右分区（设计稿）：左 PHP 版本（可点击切换）+ Nginx 状态点；右端口/回环信息
        sb = self.statusBar()
        self._sb_php = QPushButton("")
        self._sb_php.setObjectName("statusPhp")
        self._sb_php.setFlat(True)
        self._sb_php.setToolTip("点击切换当前 PHP 版本")
        self._sb_php.clicked.connect(self._pick_php_version)
        self._sb_nginx_dot = dot("gray", "Nginx 运行状态")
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
        sb.addPermanentWidget(self._sb_right)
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
        events.publish("SYSTEM", "app", "岚栈 LanStack 已就绪 · 全局状态已同步")

    @staticmethod
    def _index_of(tabs: QTabWidget, widget) -> int:
        for i in range(tabs.count()):
            if tabs.widget(i) is widget:
                return i
        return -1

    def _wrap_with_topbar(self, tabs: QTabWidget) -> QWidget:
        """页签上方插入窗口内品牌条（标题 + 描述）。"""
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_topbar())
        # 页签条底色容器：铺满整行（QTabBar 本身只有页签那么宽，铺不出整行）
        strip = QWidget()
        strip.setObjectName("tabStrip")
        strip_layout = QVBoxLayout(strip)
        strip_layout.setContentsMargins(0, 0, 0, 0)
        strip_layout.setSpacing(0)
        strip_layout.addWidget(tabs)
        layout.addWidget(strip, 1)
        return container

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

    def _build_menus(self) -> None:
        quit_action = QAction("退出", self)
        quit_action.triggered.connect(self.close)
        file_menu = self.menuBar().addMenu("文件")
        file_menu.addAction(quit_action)

        # 设置菜单：主题单选 + 字体大小单选
        settings_menu = self.menuBar().addMenu("设置")

        theme_menu = QMenu("主题", self)
        self._theme_actions = []
        current = current_theme()
        for name in THEMES:
            action = QAction(name, self, checkable=True)
            action.setChecked(name == current)
            action.triggered.connect(lambda checked, n=name: self._set_theme(n))
            theme_menu.addAction(action)
            self._theme_actions.append(action)
        settings_menu.addMenu(theme_menu)

        font_menu = QMenu("字体大小", self)
        self._font_actions = []
        size_now = current_font_size()
        for size in FONT_SIZES:
            action = QAction(f"{size} pt", self, checkable=True)
            action.setChecked(size == size_now)
            action.triggered.connect(lambda checked, s=size: self._set_font_size(s))
            font_menu.addAction(action)
            self._font_actions.append(action)
        settings_menu.addMenu(font_menu)

    def _build_topbar(self) -> QWidget:
        """窗口内顶部品牌条：标题 + 描述 + slogan（右侧服务就绪徽标）。

        Windows 下菜单栏角标容易被原生菜单挤压/裁切，品牌信息放进窗口体内更稳。
        """
        title = QLabel("岚栈 LanStack")
        title.setStyleSheet(
            "font-size: 17px; font-weight: 700; background: transparent; border: none;"
        )
        desc = QLabel("Windows PHP / Nginx 管理器")
        desc.setStyleSheet("color: #8b8b8b; background: transparent; border: none;")
        slogan = QLabel("一键启停，双擎可视。")
        slogan.setStyleSheet("color: #8b8b8b; background: transparent; border: none;")

        bar = QWidget()
        row = QHBoxLayout(bar)
        row.setContentsMargins(16, 10, 16, 0)
        row.setSpacing(10)
        row.addWidget(title)
        row.addWidget(desc)
        row.addWidget(slogan)
        row.addStretch(1)
        row.addWidget(badge("● 服务就绪", "green"))
        return bar

    def _set_theme(self, name: str) -> None:
        save_appearance(name, current_font_size())
        for action in self._theme_actions:
            action.setChecked(action.text() == name)
        apply_appearance(QApplication.instance())

    def _set_font_size(self, size: int) -> None:
        save_appearance(current_theme(), size)
        for action in self._font_actions:
            action.setChecked(action.text() == f"{size} pt")
        apply_appearance(QApplication.instance())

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

    def _sync(self) -> None:
        """状态栏统一刷新：只在值变化时写控件，避免 2 秒轮询反复重绘。"""
        active = self.php_page.mgr.active() or "未选择"
        running = self.site_page.nginx.running()
        # 不用 ▾ / ▶ 等符号：中文字体里常缺字会显示成方框，直接用中文提示可点
        php_text = f"</> PHP {active} · 点击切换"
        if self._sb_php.text() != php_text:
            self._sb_php.setText(php_text)
        nginx_text = "Nginx 运行中" if running else "Nginx 未运行"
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


def main() -> None:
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
