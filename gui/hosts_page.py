"""Hosts 页：系统 hosts 里本工具管理段的增删查（设计稿表格布局）。"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.hosts_manager import HostsManager, is_local_domain
from gui.ui import PageHeader, badge, banner, card_panel, danger, primary


class HostsPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.mgr = HostsManager()
        self.host = QLineEdit()
        self.host.setPlaceholderText("example.local")
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["域名", "解析到", "状态"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.raw = QTextEdit()
        self.raw.setReadOnly(True)
        self.raw.setFontFamily("Consolas")

        add_btn = primary("＋ 添加")
        add_btn.clicked.connect(self.add)
        refresh_btn = QPushButton("刷新")
        refresh_btn.clicked.connect(self.refresh)
        clear_btn = danger("清空")
        clear_btn.setToolTip("删除本工具管理段内的全部记录")
        clear_btn.clicked.connect(self.clear_all)

        # 权限横幅：非管理员运行时写入 hosts 会失败（设计稿：横幅 + UAC 标记）
        self.permission_banner = banner(
            "写入 hosts 需要管理员权限。当前未以管理员身份运行，新增/删除记录可能失败。",
            "warning",
        )
        if not _is_admin():
            uac = badge("UAC: 标准用户", "yellow")
            row = QHBoxLayout(self.permission_banner)
            row.addStretch(1)
            row.addWidget(uac)
        else:
            self.permission_banner.setVisible(False)

        # 记录卡片（表格 + 原始内容上下分）
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.table)
        split.addWidget(self.raw)
        list_card = card_panel()
        list_layout = QVBoxLayout(list_card)
        list_layout.setContentsMargins(12, 12, 12, 12)
        list_layout.setSpacing(8)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        list_title = QLabel("维护的记录")
        list_title.setStyleSheet("font-weight: 600; background: transparent; border: none;")
        self.count_badge = badge("0 条", "blue")
        title_row.addWidget(list_title)
        title_row.addWidget(self.count_badge)
        title_row.addStretch(1)
        title_row.addWidget(QLabel("位于 # BEGIN php-server 标记段内"))
        list_layout.addLayout(title_row)
        list_layout.addWidget(split, 1)
        list_hint = QLabel("删除站点时会自动清理对应的 .local 记录；hosts 修改前自动备份为 *.bak-时间戳")
        list_hint.setStyleSheet("color: #8b8b8b; background: transparent; border: none;")
        list_layout.addWidget(list_hint)

        # 手动添加记录卡片（设计稿：域名输入 + 解析到 127.0.0.1 + 添加）
        fixed_ip = QLabel("解析到 127.0.0.1")
        fixed_ip.setStyleSheet("color: #8b8b8b; background: transparent; border: none;")
        form = QHBoxLayout()
        form.setContentsMargins(12, 10, 12, 12)
        form.setSpacing(8)
        form.addWidget(QLabel("域名"))
        form.addWidget(self.host, 1)
        form.addWidget(fixed_ip)
        form.addWidget(add_btn)
        add_card = card_panel()
        add_card.setLayout(form)

        # 保留 IP 输入框属性（旧脚本/调用方兼容）
        self.ip = QLineEdit("127.0.0.1")
        self.ip.setVisible(False)

        self.header = PageHeader("Hosts", "系统 hosts 中由本工具维护的域名记录")
        try:
            self.header.add_tag(str(self.mgr.path))
        except Exception:  # noqa: BLE001 — 拿不到路径就不显示 tag
            pass
        self.header.add_action(refresh_btn)
        self.header.add_action(clear_btn)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        layout.addWidget(self.header)
        layout.addWidget(self.permission_banner)
        layout.addWidget(list_card, 1)
        layout.addWidget(add_card)
        self.refresh()

    # ---------- 刷新 ----------

    def refresh(self) -> None:
        try:
            entries = self.mgr.entries()
            raw = self.mgr.read()
        except Exception as exc:  # noqa: BLE001
            self.raw.setPlainText(f"读取 hosts 失败：{exc}")
            return
        self.raw.setPlainText(raw)
        self.count_badge.setText(f"{len(entries)} 条")
        self.table.setRowCount(len(entries))
        for i, (ip, host) in enumerate(entries):
            self.table.setItem(i, 0, QTableWidgetItem(host))
            self.table.setItem(i, 1, QTableWidgetItem(ip))
            ok = is_local_domain(host)
            self.table.setItem(i, 2, QTableWidgetItem("已生效" if ok else "其他"))

    def add(self) -> None:
        try:
            self.mgr.add("127.0.0.1", self.host.text())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "写入失败", str(exc))
            return
        self.host.clear()
        self.refresh()

    def remove(self, host: str | None = None) -> None:
        """删除一条记录；不传 host 时删除表格选中行。"""
        if host is None:
            row = self.table.currentRow()
            if row < 0:
                return
            item = self.table.item(row, 0)
            host = item.text() if item else None
        if not host:
            return
        try:
            self.mgr.remove(host)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "删除失败", str(exc))
            return
        self.refresh()

    def clear_all(self) -> None:
        if (
            QMessageBox.question(self, "清空", "清空本工具管理段内的全部记录？")
            != QMessageBox.StandardButton.Yes
        ):
            return
        try:
            for _ip, host in list(self.mgr.entries()):
                self.mgr.remove(host)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "清空失败", str(exc))
            return
        self.refresh()


def _is_admin() -> bool:
    """当前进程是否以管理员身份运行（写入 hosts 需要管理员权限）。"""
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001 — 非 Windows 或查询失败时按无权限处理
        return False
