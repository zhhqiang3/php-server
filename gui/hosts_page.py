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

from core import i18n
from core.hosts_manager import HostsManager, is_local_domain
from gui.busy import BusyPageMixin
from gui.ui import PageHeader, badge, banner, card_panel, danger, primary


class HostsPage(BusyPageMixin, QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.mgr = HostsManager()
        self.host = QLineEdit()
        self.host.setPlaceholderText("example.local")
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(
            [i18n.tr("hosts.col.host"), i18n.tr("hosts.col.ip"), i18n.tr("hosts.col.status")]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.raw = QTextEdit()
        self.raw.setReadOnly(True)
        self.raw.setFontFamily("Consolas")

        self._add_btn = primary(i18n.tr("hosts.add_btn"))
        self._add_btn.clicked.connect(self._on_add_clicked)
        self._refresh_btn = QPushButton(i18n.tr("common.refresh"))
        self._refresh_btn.clicked.connect(self.refresh)
        self._clear_btn = danger(i18n.tr("common.clear"))
        self._clear_btn.setToolTip(i18n.tr("hosts.clear_tip"))
        self._clear_btn.clicked.connect(self._on_clear_clicked)

        # 权限横幅：非管理员运行时写入 hosts 会失败（设计稿：横幅 + UAC 标记）
        self.permission_banner = banner(i18n.tr("hosts.perm_banner"), "warning")
        self._uac_badge: QLabel | None = None
        if not _is_admin():
            self._uac_badge = badge(i18n.tr("hosts.uac_std"), "yellow")
            banner_layout = self.permission_banner.layout()
            if banner_layout is not None:
                banner_layout.addWidget(self._uac_badge, 0, Qt.AlignmentFlag.AlignVCenter)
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
        self._list_title = QLabel(i18n.tr("hosts.list_title"))
        self._list_title.setStyleSheet("font-weight: 600; background: transparent; border: none;")
        self.count_badge = badge(i18n.tr("hosts.count_badge", n=0), "blue")
        self._marker_note = QLabel(i18n.tr("hosts.marker_note"))
        title_row.addWidget(self._list_title)
        title_row.addWidget(self.count_badge)
        title_row.addStretch(1)
        title_row.addWidget(self._marker_note)
        list_layout.addLayout(title_row)
        list_layout.addWidget(split, 1)
        self._list_hint = QLabel(i18n.tr("hosts.list_hint"))
        self._list_hint.setStyleSheet("color: #8b8b8b; background: transparent; border: none;")
        list_layout.addWidget(self._list_hint)

        # 手动添加记录卡片（设计稿：域名输入 + 解析到 127.0.0.1 + 添加）
        self._fixed_ip = QLabel(i18n.tr("hosts.resolve_ip"))
        self._fixed_ip.setStyleSheet("color: #8b8b8b; background: transparent; border: none;")
        self._host_lbl = QLabel(i18n.tr("hosts.host_label"))
        form = QHBoxLayout()
        form.setContentsMargins(12, 10, 12, 12)
        form.setSpacing(8)
        form.addWidget(self._host_lbl)
        form.addWidget(self.host, 1)
        form.addWidget(self._fixed_ip)
        form.addWidget(self._add_btn)
        add_card = card_panel()
        add_card.setLayout(form)

        # 保留 IP 输入框属性（旧脚本/调用方兼容）
        self.ip = QLineEdit("127.0.0.1")
        self.ip.setVisible(False)

        self.header = PageHeader(i18n.tr("hosts.title"), i18n.tr("hosts.subtitle"))
        try:
            self.header.add_tag(str(self.mgr.path))
        except Exception:  # noqa: BLE001 — 拿不到路径就不显示 tag
            pass
        self.header.add_action(self._refresh_btn)
        self.header.add_action(self._clear_btn)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        layout.addWidget(self.header)
        layout.addWidget(self.permission_banner)
        layout.addWidget(list_card, 1)
        layout.addWidget(add_card)
        self.refresh()

    def retranslate(self) -> None:
        self.header.title.setText(i18n.tr("hosts.title"))
        self.header.set_subtitle(i18n.tr("hosts.subtitle"))
        self.table.setHorizontalHeaderLabels(
            [i18n.tr("hosts.col.host"), i18n.tr("hosts.col.ip"), i18n.tr("hosts.col.status")]
        )
        self._add_btn.setText(i18n.tr("hosts.add_btn"))
        self._refresh_btn.setText(i18n.tr("common.refresh"))
        self._clear_btn.setText(i18n.tr("common.clear"))
        self._clear_btn.setToolTip(i18n.tr("hosts.clear_tip"))
        for lbl in self.permission_banner.findChildren(QLabel):
            if lbl.property("bannerText"):
                lbl.setText(i18n.tr("hosts.perm_banner"))
        if self._uac_badge is not None:
            self._uac_badge.setText(i18n.tr("hosts.uac_std"))
        self._list_title.setText(i18n.tr("hosts.list_title"))
        self._marker_note.setText(i18n.tr("hosts.marker_note"))
        self._list_hint.setText(i18n.tr("hosts.list_hint"))
        self._fixed_ip.setText(i18n.tr("hosts.resolve_ip"))
        self._host_lbl.setText(i18n.tr("hosts.host_label"))
        self.refresh()

    # ---------- 刷新 ----------

    def refresh(self) -> None:
        try:
            entries = self.mgr.entries()
            raw = self.mgr.read()
        except Exception as exc:  # noqa: BLE001
            self.raw.setPlainText(i18n.tr("hosts.read_fail", err=exc))
            return
        self.raw.setPlainText(raw)
        self.count_badge.setText(i18n.tr("hosts.count_badge", n=len(entries)))
        self.table.setRowCount(len(entries))
        for i, (ip, host) in enumerate(entries):
            self.table.setItem(i, 0, QTableWidgetItem(host))
            self.table.setItem(i, 1, QTableWidgetItem(ip))
            ok = is_local_domain(host)
            self.table.setItem(
                i, 2, QTableWidgetItem(i18n.tr("common.active" if ok else "common.other"))
            )

    # ---------- 按钮槽（带 loading） ----------

    def _on_add_clicked(self) -> None:
        self.busy_sync(
            i18n.tr("busy.hosts_write"),
            self.add,
            buttons=(self._add_btn,),
            overlay=False,
        )

    def _on_clear_clicked(self) -> None:
        self.busy_sync(
            i18n.tr("busy.hosts_clear"),
            self.clear_all,
            buttons=(self._clear_btn,),
            overlay=False,
        )

    def add(self) -> None:
        try:
            self.mgr.add("127.0.0.1", self.host.text())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, i18n.tr("hosts.write_fail"), str(exc))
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
            QMessageBox.critical(self, i18n.tr("common.delete_failed"), str(exc))
            return
        self.refresh()

    def clear_all(self) -> None:
        if (
            QMessageBox.question(self, i18n.tr("common.clear"), i18n.tr("hosts.clear_confirm"))
            != QMessageBox.StandardButton.Yes
        ):
            return
        try:
            for _ip, host in list(self.mgr.entries()):
                self.mgr.remove(host)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, i18n.tr("common.clear_failed"), str(exc))
            return
        self.refresh()


def _is_admin() -> bool:
    """当前进程是否以管理员身份运行（写入 hosts 需要管理员权限）。"""
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001 — 非 Windows 或查询失败时按无权限处理
        return False
