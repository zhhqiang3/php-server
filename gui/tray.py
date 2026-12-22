"""系统托盘：最小化到右下角通知区，右键菜单可打开界面 / 重启服务 / 退出。"""

from __future__ import annotations

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QAction, QIcon
from PyQt6.QtWidgets import QMenu, QSystemTrayIcon

from core import i18n
from core.paths import load_config, save_config

TRAY_MINIMIZE_KEY = "minimize_to_tray"


def minimize_to_tray_enabled() -> bool:
    """最小化 / 关闭窗口时是否收起到系统托盘（默认开启）。"""
    ui = load_config().get("ui")
    if not isinstance(ui, dict):
        return True
    return bool(ui.get(TRAY_MINIMIZE_KEY, True))


def save_minimize_to_tray(enabled: bool) -> None:
    """持久化「最小化到托盘」开关到 config.yaml 的 ui 段。"""
    cfg = load_config()
    ui = cfg.setdefault("ui", {})
    if not isinstance(ui, dict):
        ui = {}
        cfg["ui"] = ui
    ui[TRAY_MINIMIZE_KEY] = bool(enabled)
    save_config(cfg)


class TrayIcon(QObject):
    """封装 QSystemTrayIcon：左键 / 双击打开主界面，右键菜单提供常用操作。"""

    open_requested = pyqtSignal()
    restart_requested = pyqtSignal()
    quit_requested = pyqtSignal()
    message_clicked = pyqtSignal()

    def __init__(self, icon: QIcon, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._tray = QSystemTrayIcon(icon, self)
        self._menu = QMenu()
        self._open_action = QAction(self._menu)
        self._restart_action = QAction(self._menu)
        self._quit_action = QAction(self._menu)
        self._open_action.triggered.connect(lambda _checked=False: self.open_requested.emit())
        self._restart_action.triggered.connect(lambda _checked=False: self.restart_requested.emit())
        self._quit_action.triggered.connect(lambda _checked=False: self.quit_requested.emit())
        self._menu.addAction(self._open_action)
        self._menu.addAction(self._restart_action)
        self._menu.addSeparator()
        self._menu.addAction(self._quit_action)
        self._tray.setContextMenu(self._menu)
        self._tray.activated.connect(self._on_activated)
        self._tray.messageClicked.connect(self.message_clicked.emit)
        self.retranslate()

    @staticmethod
    def is_available() -> bool:
        return QSystemTrayIcon.isSystemTrayAvailable()

    def show(self) -> None:
        self._tray.show()

    def hide(self) -> None:
        self._tray.hide()

    def isVisible(self) -> bool:
        return self._tray.isVisible()

    def show_message(self, title: str, body: str, msecs: int = 4000) -> None:
        """在右下角弹出一条非模态气泡通知（托盘不可用时静默跳过）。"""
        if not self._tray.isVisible():
            return
        self._tray.showMessage(title, body, QSystemTrayIcon.MessageIcon.Information, msecs)

    def retranslate(self, lang: str | None = None) -> None:
        code = lang or i18n.current_language()
        self._tray.setToolTip(i18n.tr("tray.app_name", code))
        self._open_action.setText(i18n.tr("tray.open", code))
        self._restart_action.setText(i18n.tr("tray.restart_services", code))
        self._quit_action.setText(i18n.tr("tray.quit", code))

    # ---------- 测试辅助 ----------
    def actions(self) -> tuple[QAction, QAction, QAction]:
        return self._open_action, self._restart_action, self._quit_action

    def trigger(self, name: str) -> None:
        """按名称触发右键菜单项：open / restart / quit。"""
        mapping = {
            "open": self._open_action,
            "restart": self._restart_action,
            "quit": self._quit_action,
        }
        mapping[name].trigger()

    def _on_activated(self, reason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.open_requested.emit()