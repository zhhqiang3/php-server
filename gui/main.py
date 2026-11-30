"""岚栈 LanStack — Windows PHP / Nginx 管理器主窗口。"""

from __future__ import annotations

import sys
from pathlib import Path

if not getattr(sys, "frozen", False):  # 打包后的 exe 不需要 sys.path 处理
    ROOT = Path(__file__).resolve().parent.parent
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QStatusBar,
    QTabWidget,
    QWidget,
)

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
from gui.ui import badge, dot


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
        self.setCentralWidget(tabs)

        self._build_menus()

        self.setStatusBar(QStatusBar())
        # 状态栏左右分区（设计稿）：左 PHP 版本 + Nginx 状态点；右端口/回环信息
        sb = self.statusBar()
        self._sb_php = QLabel("")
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
        # PHP 列表点「查看配置」-> 切到 php.ini 页
        self.php_page.view_ini_requested.connect(self.show_ini)
        # php.ini 页点「返回」-> 回到 PHP 列表
        self.ini_page.closed.connect(self.show_php)
        self._sync()

    @staticmethod
    def _index_of(tabs: QTabWidget, widget) -> int:
        for i in range(tabs.count()):
            if tabs.widget(i) is widget:
                return i
        return -1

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
        # 菜单栏左侧品牌区：岚栈 LanStack · 副标题 · slogan
        brand = QLabel(
            "<span style='font-weight:600'>岚栈 LanStack</span>"
            "&nbsp;&nbsp;<span style='color:#8b8b8b'>Windows PHP / Nginx 管理器</span>"
            "&nbsp;&nbsp;<span style='color:#8b8b8b'>一键启停，双擎可视。</span>"
        )
        brand.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.menuBar().setCornerWidget(brand, Qt.Corner.TopLeftCorner)
        # 右侧：服务就绪徽标（设计稿顶栏）
        self.menuBar().setCornerWidget(
            badge("● 服务就绪", "green"), Qt.Corner.TopRightCorner
        )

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
        active = self.php_page.mgr.active() or "未选择"
        running = self.site_page.nginx.running()
        self._sb_php.setText(f"</> PHP {active}")
        self._sb_nginx.setText("Nginx 运行中" if running else "Nginx 未运行")
        self._sb_nginx_dot.setProperty("kind", "green" if running else "gray")
        from gui.ui import restyle

        restyle(self._sb_nginx_dot)
        # 兼容旧行为：瞬态消息仍然走 showMessage
        self.statusBar().showMessage(f"PHP {active}    {'Nginx 运行中' if running else 'Nginx 未运行'}")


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
