"""Hosts 页：系统 hosts 里本工具管理段的增删查。"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.hosts_manager import HostsManager
from gui.ui import PageHeader, banner, card_panel, danger, primary


class HostsPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.mgr = HostsManager()
        self.ip = QLineEdit("127.0.0.1")
        self.ip.setMaximumWidth(140)
        self.host = QLineEdit()
        self.host.setPlaceholderText("example.local")
        self.list = QListWidget()
        self.raw = QTextEdit()
        self.raw.setReadOnly(True)
        self.raw.setFontFamily("Consolas")

        add_btn = primary("添加")
        add_btn.clicked.connect(self.add)
        del_btn = danger("删除所选")
        del_btn.clicked.connect(self.remove)
        refresh_btn = QPushButton("刷新")
        refresh_btn.clicked.connect(self.refresh)

        # 权限横幅：非管理员运行时写入 hosts 会失败（设计稿约定用横幅不用弹窗）
        self.permission_banner = banner(
            "写入 hosts 需要管理员权限。当前未以管理员身份运行，新增/删除记录可能失败。",
            "warning",
        )
        self.permission_banner.setVisible(not _is_admin())

        # 手动添加记录卡片
        form = QHBoxLayout()
        form.setContentsMargins(12, 10, 12, 12)
        form.setSpacing(8)
        form.addWidget(QLabel("IP"))
        form.addWidget(self.ip)
        form.addWidget(QLabel("域名"))
        form.addWidget(self.host, 1)
        form.addWidget(add_btn)
        add_card = card_panel()
        add_card.setLayout(form)

        # 记录列表卡片（列表 + 原始内容上下分）
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.list)
        split.addWidget(self.raw)
        list_card = card_panel()
        list_layout = QVBoxLayout(list_card)
        list_layout.setContentsMargins(12, 12, 12, 12)
        list_layout.setSpacing(8)
        list_title = QLabel("维护的记录")
        list_title.setStyleSheet("font-weight: 600; background: transparent; border: none;")
        list_hint = QLabel("位于 hosts 的 # BEGIN php-server 标记段内；删除站点时会自动清理对应 .local 记录")
        list_hint.setStyleSheet("color: #888; background: transparent; border: none;")
        list_layout.addWidget(list_title)
        list_layout.addWidget(split, 1)
        list_layout.addWidget(list_hint)

        self.header = PageHeader("Hosts", "系统 hosts 中由本工具管理的域名记录")
        self.header.add_action(refresh_btn)
        self.header.add_action(del_btn)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)
        layout.addWidget(self.header)
        layout.addWidget(self.permission_banner)
        layout.addWidget(list_card, 1)
        layout.addWidget(add_card)
        self.refresh()

    def refresh(self) -> None:
        self.list.clear()
        try:
            for ip, host in self.mgr.entries():
                self.list.addItem(f"{ip}  {host}")
            self.raw.setPlainText(self.mgr.read())
        except Exception as exc:  # noqa: BLE001
            self.raw.setPlainText(f"读取 hosts 失败：{exc}")

    def add(self) -> None:
        try:
            self.mgr.add(self.ip.text(), self.host.text())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "写入失败", str(exc))
            return
        self.host.clear()
        self.refresh()

    def remove(self) -> None:
        item = self.list.currentItem()
        if item is None:
            return
        host = item.text().split()[-1]
        try:
            self.mgr.remove(host)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "删除失败", str(exc))
            return
        self.refresh()


def _is_admin() -> bool:
    """当前进程是否以管理员身份运行（写入 hosts 需要管理员权限）。"""
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001 — 非 Windows 或查询失败时按无权限处理
        return False
