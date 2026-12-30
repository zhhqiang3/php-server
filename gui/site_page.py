"""站点页：站点列表（弹窗增改）、单独编辑站点配置，启动 Nginx 与 php-cgi。"""

from __future__ import annotations

import re
import webbrowser
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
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
from core.cgi_manager import CgiManager
from core.hosts_manager import is_local_domain
from core.nginx_manager import NginxManager
from core.php_manager import PHPManager
from core.site_manager import SiteManager, cgi_port_for
from gui.busy import BusyPageMixin
from gui.site_dialog import SiteDialog
from gui.ui import PageHeader, badge, card_panel, danger, dot, primary

# 列表列号（表头点击排序用）
COL_NAME = 0
COL_CREATED = 6
ARROW_ASC = " ▲"
ARROW_DESC = " ▼"


def _version_key(text: str) -> tuple[int, ...]:
    """PHP 版本号按数字段比较：8.4.27 > 8.3.36。非数字段按 0 兜底。"""
    parts = []
    for chunk in str(text or "").split("."):
        try:
            parts.append(int(chunk))
        except ValueError:
            parts.append(0)
    return tuple(parts)


# 表格里的创建时间只显示到分钟，完整秒数在右侧详情里看
def _short_stamp(value: object) -> str:
    text = str(value or "")
    return text[:16] if len(text) >= 16 else text


class SitePage(BusyPageMixin, QWidget):
    def __init__(self, php: PHPManager) -> None:
        super().__init__()
        self.php = php
        self.sites = SiteManager()
        self.nginx = NginxManager()
        self.cgi = CgiManager()

        # --- 站点列表（设计稿：搜索框 + 计数徽标 + 7 列表格，点击表头排序） ---
        self._sort_col = COL_NAME
        self._sort_desc = False
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(self._header_labels())
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        # 前 6 列按内容收紧，最后的「创建时间」吃剩余宽度，7 列在默认窗口宽度下不用横向滚动
        header = self.table.horizontalHeader()
        header.setStretchLastSection(True)
        for col in range(6):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        header.setSectionsClickable(True)
        header.setToolTip(i18n.tr("site.sort_tip"))
        header.sectionClicked.connect(self._on_header_clicked)
        self.table.itemSelectionChanged.connect(self._load_selected)
        self.table.doubleClicked.connect(self._on_edit_clicked)

        self.search = QLineEdit()
        self.search.setPlaceholderText(i18n.tr("site.search_placeholder"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self.refresh())
        self.count_badge = badge(i18n.tr("home.sites_count", n=0), "gray")

        self._add_btn = primary(i18n.tr("home.add_site"))
        self._add_btn.clicked.connect(self._on_add_clicked)
        self._edit_btn = QPushButton(i18n.tr("common.edit"))
        self._edit_btn.clicked.connect(self._on_edit_clicked)
        self._del_btn = danger(i18n.tr("site.delete_selected"))
        self._del_btn.clicked.connect(self._on_remove_clicked)
        self._open_btn = QPushButton(i18n.tr("common.open"))
        self._open_btn.setToolTip(i18n.tr("site.open_tip"))
        self._open_btn.clicked.connect(self.open_site)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(10, 8, 10, 10)
        buttons.setSpacing(8)
        for b in (self._edit_btn, self._open_btn, self._del_btn):
            buttons.addWidget(b)
        buttons.addStretch(1)

        search_row = QHBoxLayout()
        search_row.setContentsMargins(10, 10, 10, 8)
        search_row.setSpacing(8)
        search_row.addWidget(self.search, 1)
        search_row.addWidget(self.count_badge)

        # --- 左栏：站点列表（卡片容器） ---
        left_card = card_panel()
        left_layout = QVBoxLayout(left_card)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(0)
        left_layout.addLayout(search_row)
        left_layout.addWidget(self.table, 1)
        left_layout.addLayout(buttons)
        self._table_hint = QLabel(i18n.tr("site.table_hint"))
        self._table_hint.setStyleSheet(
            "color: #8b8b8b; background: transparent; border: none; padding: 0 10px 8px;"
        )
        left_layout.addWidget(self._table_hint)

        # --- 右栏：站点详情 + 配置片段（卡片容器） ---
        self.detail_rows: dict[str, QLabel] = {}
        self._detail_field_labels: dict[str, QLabel] = {}
        detail_box = QWidget()
        detail_form = QFormLayout(detail_box)
        detail_form.setContentsMargins(0, 0, 0, 0)
        detail_form.setHorizontalSpacing(18)
        detail_form.setVerticalSpacing(6)
        for key, tr_key in (
            ("host", "site.detail.host"),
            ("port", "site.detail.port"),
            ("root", "site.detail.root"),
            ("php", "site.detail.php"),
            ("created_at", "site.detail.created_at"),
            ("cgi", "site.detail.cgi"),
        ):
            lbl = QLabel(i18n.tr(tr_key))
            value = QLabel("—")
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self._detail_field_labels[key] = lbl
            self.detail_rows[key] = value
            detail_form.addRow(lbl, value)
        self.detail_badge = badge("", "gray")
        self._detail_status_lbl = QLabel(i18n.tr("site.detail.status"))
        detail_form.addRow(self._detail_status_lbl, self.detail_badge)
        detail_box.setVisible(False)
        self.detail_box = detail_box

        self.conf_title = QLabel(i18n.tr("site.conf_title_empty"))
        self.conf_title.setStyleSheet("font-weight: 600; background: transparent;")
        self.conf = QTextEdit()
        self.conf.setFontFamily("Consolas")
        self.conf.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        self._save_conf_btn = primary(i18n.tr("site.save_conf"))
        self._save_conf_btn.clicked.connect(self._on_save_conf_clicked)
        self._reload_conf_btn = QPushButton(i18n.tr("site.reload_conf_file"))
        self._reload_conf_btn.clicked.connect(self._load_selected)
        self._test_btn = QPushButton(i18n.tr("site.test_nginx"))
        self._test_btn.clicked.connect(self._on_test_config_clicked)

        conf_buttons = QHBoxLayout()
        conf_buttons.setContentsMargins(10, 0, 10, 10)
        conf_buttons.setSpacing(8)
        for b in (self._save_conf_btn, self._reload_conf_btn, self._test_btn):
            conf_buttons.addWidget(b)
        conf_buttons.addStretch(1)

        conf_box = card_panel()
        conf_layout = QVBoxLayout(conf_box)
        conf_layout.setContentsMargins(12, 12, 12, 12)
        conf_layout.setSpacing(10)
        conf_layout.addWidget(self.conf_title)
        conf_layout.addWidget(detail_box)
        conf_layout.addWidget(self.conf, 1)
        conf_layout.addLayout(conf_buttons)

        # --- 底部控制条：Nginx 与 php-cgi 的状态 + 启停 ---
        self.toggle_btn = primary(i18n.tr("site.start_nginx"))
        self.toggle_btn.clicked.connect(self._on_toggle_nginx_clicked)
        self._reload_btn = QPushButton(i18n.tr("common.reload_conf"))
        self._reload_btn.clicked.connect(self._on_reload_clicked)
        self.cgi_check = QCheckBox(i18n.tr("site.cgi_check"))
        self.cgi_check.setChecked(True)
        self.cgi_info = QLabel(i18n.tr("site.cgi_not_running"))
        self.cgi_info.setStyleSheet("color: #888; background: transparent; border: none;")
        self.nginx_dot = dot("gray", i18n.tr("status.nginx_tip"))

        nginx_group = QHBoxLayout()
        nginx_group.setSpacing(8)
        nginx_group.addWidget(self.nginx_dot)
        nginx_group.addWidget(_group_label("Nginx"))
        nginx_group.addWidget(self.toggle_btn)
        nginx_group.addWidget(self._reload_btn)

        cgi_group = QHBoxLayout()
        cgi_group.setSpacing(8)
        cgi_group.addWidget(_group_label("php-cgi"))
        self._cgi_btns: list[tuple[str, QPushButton]] = []
        for tr_key, slot in (
            ("common.start", self._on_start_cgi_clicked),
            ("common.restart", self._on_restart_cgi_clicked),
            ("common.stop", self._on_stop_cgi_clicked),
        ):
            btn = QPushButton(i18n.tr(tr_key))
            btn.clicked.connect(slot)
            cgi_group.addWidget(btn)
            self._cgi_btns.append((tr_key, btn))

        controls = QHBoxLayout()
        controls.setContentsMargins(12, 8, 12, 8)
        controls.setSpacing(16)
        controls.addLayout(nginx_group)
        controls.addWidget(self.cgi_check)
        controls.addSpacing(8)
        controls.addLayout(cgi_group)
        controls.addStretch(1)
        controls.addWidget(self.cgi_info)
        control_bar = card_panel()
        control_bar.setLayout(controls)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(left_card)
        split.addWidget(conf_box)
        split.setSizes([560, 420])

        # 标题栏右侧放「新增站点」，列表下方留行内操作
        self.header = PageHeader(i18n.tr("site.title"), i18n.tr("site.subtitle"))
        self.header.add_action(self._add_btn)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        layout.addWidget(self.header)
        layout.addWidget(split, 1)
        layout.addWidget(control_bar)
        self.refresh()

    @staticmethod
    def _column_labels() -> list[str]:
        return [
            i18n.tr("site.col.name"),
            i18n.tr("site.col.host"),
            i18n.tr("site.col.port"),
            i18n.tr("site.col.php"),
            i18n.tr("site.col.status"),
            i18n.tr("site.col.fastcgi"),
            i18n.tr("site.col.created_at"),
        ]

    def _header_labels(self) -> list[str]:
        """表头文案：当前排序列后面带 ▲（升序）/ ▼（降序）指示。"""
        labels = self._column_labels()
        col = int(getattr(self, "_sort_col", COL_NAME))
        if 0 <= col < len(labels):
            labels[col] += ARROW_DESC if getattr(self, "_sort_desc", False) else ARROW_ASC
        return labels

    def retranslate(self) -> None:
        self.header.title.setText(i18n.tr("site.title"))
        self.header.set_subtitle(i18n.tr("site.subtitle"))
        self.table.setHorizontalHeaderLabels(self._header_labels())
        self.table.horizontalHeader().setToolTip(i18n.tr("site.sort_tip"))
        self.search.setPlaceholderText(i18n.tr("site.search_placeholder"))
        self._add_btn.setText(i18n.tr("home.add_site"))
        self._edit_btn.setText(i18n.tr("common.edit"))
        self._del_btn.setText(i18n.tr("site.delete_selected"))
        self._open_btn.setText(i18n.tr("common.open"))
        self._open_btn.setToolTip(i18n.tr("site.open_tip"))
        self._table_hint.setText(i18n.tr("site.table_hint"))
        for key, lbl in self._detail_field_labels.items():
            lbl.setText(i18n.tr(f"site.detail.{key}"))
        self._detail_status_lbl.setText(i18n.tr("site.detail.status"))
        self._save_conf_btn.setText(i18n.tr("site.save_conf"))
        self._reload_conf_btn.setText(i18n.tr("site.reload_conf_file"))
        self._test_btn.setText(i18n.tr("site.test_nginx"))
        self._reload_btn.setText(i18n.tr("common.reload_conf"))
        self.cgi_check.setText(i18n.tr("site.cgi_check"))
        self.nginx_dot.setToolTip(i18n.tr("status.nginx_tip"))
        for tr_key, btn in self._cgi_btns:
            btn.setText(i18n.tr(tr_key))
        self.refresh()

    # ---------- 列表 ----------

    def _on_header_clicked(self, col: int) -> None:
        """点击表头排序：同列再点切换升/降序，点新列默认升序（创建时间默认新→旧）。"""
        if col < 0 or col >= self.table.columnCount():
            return
        if col == int(getattr(self, "_sort_col", COL_NAME)):
            self._sort_desc = not bool(getattr(self, "_sort_desc", False))
        else:
            self._sort_col = col
            self._sort_desc = col == COL_CREATED
        self.table.setHorizontalHeaderLabels(self._header_labels())
        self.refresh()

    def _sorted(self, rows: list[dict]) -> list[dict]:
        """按当前排序列/方向重排站点；名称先排一遍作为稳定兜底。"""
        col = int(getattr(self, "_sort_col", COL_NAME))
        desc = bool(getattr(self, "_sort_desc", False))
        ordered = sorted(rows, key=lambda s: str(s.get("name", "")))
        if col == 1:
            ordered.sort(key=lambda s: str(s.get("host", "")).lower())
        elif col == 2:
            ordered.sort(key=lambda s: int(s.get("port") or 0))
        elif col == 3:
            ordered.sort(key=lambda s: _version_key(str(s.get("php") or "")))
        elif col == 4:
            # 状态列整表一致（Nginx 全局），排序无实际意义，仅保留表头指示
            pass
        elif col == 5:
            ordered.sort(key=lambda s: int(cgi_port_for(s, self.php)))
        elif col == COL_CREATED:
            ordered.sort(key=lambda s: str(s.get("created_at") or ""))
        if desc:
            ordered.reverse()
        return ordered

    def refresh(self) -> None:
        selected = self._selected_name()
        needle = self.search.text().strip().lower() if hasattr(self, "search") else ""
        rows = self.sites.list_sites()
        if needle:
            rows = [
                s
                for s in rows
                if needle in str(s.get("name", "")).lower()
                or needle in str(s.get("host", "")).lower()
                or needle in str(s.get("port", "")).lower()
            ]
        rows = self._sorted(rows)
        self.count_badge.setText(i18n.tr("home.sites_count", n=len(rows)))
        running = self.nginx.running()
        self.table.setRowCount(len(rows))
        for i, site in enumerate(rows):
            values = [
                site.get("name", ""),
                site.get("host", ""),
                str(site.get("port", "")),
                site.get("php", ""),
                i18n.tr("common.running" if running else "common.stopped"),
                f"127.0.0.1:{cgi_port_for(site, self.php)}",
                _short_stamp(site.get("created_at")),
            ]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if col == 6:
                    item.setToolTip(str(site.get("created_at") or ""))
                self.table.setItem(i, col, item)

        names = [s["name"] for s in rows]
        if selected in names:
            self.table.selectRow(names.index(selected))
        elif rows:
            self.table.selectRow(0)
        else:
            self._load_selected()
        self._update_cgi_info()
        self._sync_toggle_btn()

    def _selected_name(self) -> str | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        return item.text() if item else None

    def _site(self) -> dict | None:
        name = self._selected_name()
        return self.sites.get(name) if name else None

    def _load_selected(self) -> None:
        site = self._site()
        if site is None:
            self.conf.clear()
            self.conf.setEnabled(False)
            self.detail_box.setVisible(False)
            self.conf_title.setText(i18n.tr("site.conf_title_empty"))
            return
        self.conf.setEnabled(True)
        self.detail_box.setVisible(True)
        self.conf_title.setText(i18n.tr("site.conf_title_fmt", name=site["name"]))
        # 详情键值区（设计稿右栏上半部分）
        running = self.nginx.running()
        cgi_port = cgi_port_for(site, self.php)
        self.detail_rows["host"].setText(str(site.get("host", "")))
        self.detail_rows["port"].setText(f"{site.get('port', '')} (HTTP)")
        self.detail_rows["root"].setText(str(site.get("root", "")))
        self.detail_rows["php"].setText(f"{site.get('php', '')} (CLI / FPM)")
        created_row = self.detail_rows.get("created_at")
        if created_row is not None:
            created_row.setText(str(site.get("created_at") or "—"))
        self.detail_rows["cgi"].setText(str(cgi_port))
        self.detail_badge.setText(i18n.tr("common.running" if running else "common.stopped"))
        self.detail_badge.setProperty("kind", "green" if running else "gray")
        from gui.ui import restyle

        restyle(self.detail_badge)
        self.conf.setPlainText(self.sites.read_conf(site["name"]))

    # ---------- 增删改（弹窗） ----------

    def add(self) -> None:
        dlg = SiteDialog(self, self.sites, self.php)
        if dlg.exec() != SiteDialog.DialogCode.Accepted or not dlg.result_site:
            return
        self.refresh()
        site = dlg.result_site
        # 按当前排序后的表格选中新增站点（不能拿默认名称序的下标直接套）
        self._select_by_name(site["name"])
        self._apply_changes(i18n.tr("site.msg.added", name=site["name"]))

    def _select_by_name(self, name: str) -> None:
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.text() == name:
                self.table.selectRow(row)
                return

    def edit(self) -> None:
        name = self._selected_name()
        if not name:
            QMessageBox.information(self, i18n.tr("common.tip"), i18n.tr("site.msg.select_edit"))
            return
        old = self.sites.get(name) or {}
        dlg = SiteDialog(self, self.sites, self.php, edit_name=name)
        if dlg.exec() != SiteDialog.DialogCode.Accepted or not dlg.result_site:
            return
        site = dlg.result_site
        # 端口/域名/根目录/PHP 版本变了时，同步片段里的对应字段（保留其它手写内容）
        if (
            int(old.get("port", 0)) != int(site.get("port", 0))
            or old.get("host") != site.get("host")
            or old.get("root") != site.get("root")
            or old.get("php") != site.get("php")
        ):
            self._sync_conf_fields(name)
        self.sites.touch(name)  # 编辑视为使用，刷新「最近使用」排序
        self.refresh()
        self._apply_changes(i18n.tr("site.msg.updated"))

    def _apply_changes(self, message: str) -> None:
        """站点增改后立刻生效：Nginx 在跑就重载配置并对齐 php-cgi。

        不重载的话 nginx 内存里还是旧配置，新域名匹配不到任何 server_name，
        请求会落到该端口的第一个 server 块上，看起来就像"PHP 版本不对"。
        """
        if not self.nginx.running():
            self.window().statusBar().showMessage(
                i18n.tr("site.msg.apply_stopped", msg=message), 5000
            )
            return
        try:
            self.nginx.reload()
            if self.cgi_check.isChecked():
                self.cgi.sync_all()
        except Exception as exc:  # noqa: BLE001
            _err(self, i18n.tr("site.msg.reload_fail"), exc)
            self._update_cgi_info()
            return
        self._update_cgi_info()
        self.window().statusBar().showMessage(i18n.tr("site.msg.apply_done", msg=message), 5000)

    def _sync_conf_fields(self, name: str) -> None:
        site = self.sites.get(name)
        text = self.sites.read_conf(name)
        if site is None or not text:
            return
        text = re.sub(
            r"(\blisten\s+)\d+",
            lambda m: f"{m.group(1)}{site['port']}",
            text,
            count=1,
        )
        text = re.sub(
            r"(\bserver_name\s+)[^;\s]+",
            lambda m: f"{m.group(1)}{site['host']}",
            text,
            count=1,
        )
        if site.get("root"):
            root_posix = Path(site["root"]).as_posix()
            text = re.sub(
                r"^(\s*root\s+)[^;]+(;\s*)$",
                lambda m: f"{m.group(1)}{root_posix}{m.group(2)}",
                text,
                count=1,
                flags=re.MULTILINE,
            )
        # PHP 版本变了，fastcgi 端口也跟着变
        cgi_port = cgi_port_for(site, self.php)
        text = re.sub(
            r"(\bfastcgi_pass\s+127\.0\.0\.1:)\d+",
            lambda m: f"{m.group(1)}{cgi_port}",
            text,
            count=1,
        )
        text = re.sub(
            r"(#\s*php version:\s*)\S+",
            lambda m: f"{m.group(1)}{site.get('php', '')}",
            text,
            count=1,
        )
        self.sites.write_conf(name, text)

    def remove(self) -> None:
        name = self._selected_name()
        if not name:
            return
        if (
            QMessageBox.question(
                self,
                i18n.tr("common.delete"),
                i18n.tr("site.msg.delete_confirm", name=name),
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        site = self.sites.get(name)
        self.sites.remove(name)
        self.refresh()
        # 站点没了，它占用的 hosts 记录也一并清掉
        self._cleanup_hosts(site)
        self._apply_changes(i18n.tr("site.msg.deleted", name=name))

    def _cleanup_hosts(self, site: dict | None) -> None:
        """删除本工具写入的 .local 域名记录（只动本工具管理的标记段，且无其他站点共用时才删）。"""
        if not site:
            return
        host = str(site.get("host") or "").strip()
        if not is_local_domain(host):
            return
        still_used = any(
            str(s.get("host") or "").strip().lower() == host.lower()
            for s in self.sites.list_sites()
        )
        if still_used:
            return
        try:
            from core.hosts_manager import HostsManager

            HostsManager().remove(host)
        except Exception:  # noqa: BLE001 — hosts 清理失败不影响删除站点
            pass

    # ---------- 打开站点 ----------

    def open_site(self) -> None:
        """用默认浏览器打开选中站点的地址。"""
        site = self._site()
        if site is None:
            QMessageBox.information(self, i18n.tr("common.tip"), i18n.tr("site.msg.select_open"))
            return
        if self._open_site(site):
            self.refresh()

    def open_site_by_name(self, name: str) -> bool:
        """按站点名用浏览器打开（首页站点卡用），同样记为最近使用。"""
        site = self.sites.get(name)
        if site is None:
            return False
        ok = self._open_site(site)
        if ok:
            self.refresh()
        return ok

    def _open_site(self, site: dict) -> bool:
        host = str(site.get("host") or "127.0.0.1").strip()
        port = int(site.get("port") or 80)
        url = f"http://{host}:{port}/"
        try:
            webbrowser.open(url)
        except Exception as exc:  # noqa: BLE001
            _err(self, i18n.tr("site.msg.open_fail"), exc)
            return False
        self.sites.touch(site.get("name", ""))
        self._status(i18n.tr("site.msg.opened", url=url))
        return True

    def save_conf(self) -> None:
        name = self._selected_name()
        if not name:
            QMessageBox.information(self, i18n.tr("common.tip"), i18n.tr("site.msg.select_site"))
            return
        self.sites.write_conf(name, self.conf.toPlainText())
        self.sites.write_nginx_conf()
        self.sites.touch(name)  # 改配置也算使用
        self.window().statusBar().showMessage(i18n.tr("site.msg.conf_saved"), 5000)

    # ---------- Nginx / php-cgi ----------

    def _status(self, text: str, timeout: int = 5000) -> None:
        try:
            self.window().statusBar().showMessage(text, timeout)
        except Exception:  # noqa: BLE001 — 独立页面没有状态栏时静默
            pass

    # 线程安全的 work（只碰进程/文件）与 UI 线程的 apply 分开写：
    # 按钮走 busy_run（后台线程 + loading），同步方法保持原语义供内部/测试直接调用。

    def _work_start(self, with_cgi: bool) -> None:
        if with_cgi:
            # 上次会话遗留的 php-cgi 会占着端口，先清掉
            self.cgi.cleanup_stale()
            self.cgi.sync_all()
        self.nginx.start()

    def _apply_start(self, _payload: object = None) -> None:
        self._update_cgi_info()
        self._sync_toggle_btn()
        self._status(i18n.tr("site.msg.nginx_started"))

    def _fail_start(self, message: str) -> None:
        _err(self, i18n.tr("site.msg.start_fail"), message)
        self._update_cgi_info()

    def start(self) -> None:
        try:
            self._work_start(self.cgi_check.isChecked())
        except Exception as exc:  # noqa: BLE001
            self._fail_start(str(exc))
            return
        self._apply_start()

    def _work_stop(self) -> None:
        self.nginx.stop()
        self.cgi.stop_all()

    def _apply_stop(self, _payload: object = None) -> None:
        self._update_cgi_info()
        self._sync_toggle_btn()

    def _fail_stop(self, message: str) -> None:
        _err(self, i18n.tr("site.msg.stop_fail"), message)
        self._apply_stop()

    def stop(self) -> None:
        try:
            self._work_stop()
        except Exception as exc:  # noqa: BLE001
            _err(self, i18n.tr("site.msg.stop_fail"), exc)
        self._apply_stop()

    def toggle_nginx(self) -> None:
        """启动/停止共用一个按钮，按当前状态切换。"""
        if self.nginx.running():
            self.stop()
            self._status(i18n.tr("site.msg.nginx_stopped"))
        else:
            self.start()

    def _on_toggle_nginx_clicked(self) -> None:
        if self.nginx.running():
            self.busy_run(
                i18n.tr("busy.nginx_stop"),
                self._work_stop,
                apply=self._apply_stop,
                on_error=self._fail_stop,
                buttons=(self.toggle_btn,),
                detail=i18n.tr("busy.detail.stack"),
            )
            return
        with_cgi = self.cgi_check.isChecked()
        self.busy_run(
            i18n.tr("busy.nginx_start"),
            lambda: self._work_start(with_cgi),
            apply=self._apply_start,
            on_error=self._fail_start,
            buttons=(self.toggle_btn,),
            detail=i18n.tr("busy.detail.stack"),
        )

    def _sync_toggle_btn(self) -> None:
        """按 Nginx 运行状态切换按钮文案与样式。"""
        running = self.nginx.running()
        self.toggle_btn.setText(i18n.tr("site.stop_nginx" if running else "site.start_nginx"))
        self.toggle_btn.setProperty("role", "danger" if running else "primary")
        from gui.ui import restyle

        restyle(self.toggle_btn)
        # 状态点只在完整构建的页面里存在（测试用手动装配的最小对象）
        dot_widget = getattr(self, "nginx_dot", None)
        if dot_widget is not None:
            dot_widget.setProperty("kind", "green" if running else "gray")
            restyle(dot_widget)

    def _work_reload(self, with_cgi: bool) -> None:
        self.nginx.reload()
        if with_cgi:
            # 配置可能变了，php-cgi 也要跟着对齐（换版本时旧进程要停）
            self.cgi.sync_all()

    def _apply_reload(self, _payload: object = None) -> None:
        self._update_cgi_info()
        self._status(i18n.tr("site.msg.reloaded"))

    def _fail_reload(self, message: str) -> None:
        _err(self, i18n.tr("site.msg.reload_fail"), message)

    def reload(self) -> None:
        try:
            self._work_reload(self.cgi_check.isChecked())
        except Exception as exc:  # noqa: BLE001
            self._fail_reload(str(exc))
            return
        self._apply_reload()

    def _on_reload_clicked(self) -> None:
        with_cgi = self.cgi_check.isChecked()
        self.busy_run(
            i18n.tr("busy.nginx_reload"),
            lambda: self._work_reload(with_cgi),
            apply=self._apply_reload,
            on_error=self._fail_reload,
            buttons=(self._reload_btn,),
        )

    def _work_test_config(self) -> str:
        return self.nginx.test_config()

    def _apply_test_config(self, payload: object) -> None:
        output = str(payload) if payload else ""
        QMessageBox.information(
            self, i18n.tr("site.msg.conf_ok"), output or i18n.tr("site.msg.nginx_t_ok")
        )

    def test_config(self) -> None:
        try:
            output = self._work_test_config()
        except Exception as exc:  # noqa: BLE001
            _err(self, i18n.tr("site.msg.conf_invalid"), exc)
            return
        self._apply_test_config(output)

    def _on_test_config_clicked(self) -> None:
        self.busy_run(
            i18n.tr("busy.nginx_test"),
            self._work_test_config,
            apply=self._apply_test_config,
            err_title=i18n.tr("site.msg.conf_invalid"),
            buttons=(self._test_btn,),
        )

    def _update_cgi_info(self) -> None:
        """php-cgi 状态 pills（设计稿底部控制条右侧的绿色胶囊行）。"""
        ports = self.cgi.running_ports()
        if ports:
            pills = "　".join(
                f"<span style='color:#2ecc71'>●</span> {i18n.tr('site.cgi_port_item', v=v, p=p)}"
                for v, p in sorted(ports)
            )
            text = f"php-cgi：{pills}"
        else:
            text = i18n.tr("site.cgi_not_running")
        state = i18n.tr("common.running" if self.nginx.running() else "common.not_running")
        self.cgi_info.setText(f"{text}    Nginx：{state}")

    # ---------- php-cgi 单独控制 ----------

    def _work_restart_cgi(self) -> list:
        return self.cgi.restart_all()

    def _apply_restart_cgi(self, payload: object) -> None:
        started = payload if isinstance(payload, list) else []
        self._update_cgi_info()
        detail = (
            "，".join(f"{v} :{p}" for v, p in started) if started else i18n.tr("site.msg.no_sites")
        )
        self._status(i18n.tr("site.msg.cgi_restarted", detail=detail))

    def _fail_restart_cgi(self, message: str) -> None:
        _err(self, i18n.tr("site.msg.cgi_restart_fail"), message)
        self._update_cgi_info()

    def restart_cgi(self) -> None:
        """重启 php-cgi：按当前站点的 PHP 版本重新拉起各端口。"""
        try:
            started = self._work_restart_cgi()
        except Exception as exc:  # noqa: BLE001
            self._fail_restart_cgi(str(exc))
            return
        self._apply_restart_cgi(started)

    def _work_start_cgi(self) -> list:
        self.cgi.cleanup_stale()
        return self.cgi.sync_all()

    def _apply_start_cgi(self, payload: object) -> None:
        started = payload if isinstance(payload, list) else []
        self._update_cgi_info()
        detail = (
            "，".join(f"{v} :{p}" for v, p in started) if started else i18n.tr("site.msg.no_sites")
        )
        self._status(i18n.tr("site.msg.cgi_started", detail=detail))

    def _fail_start_cgi(self, message: str) -> None:
        _err(self, i18n.tr("site.msg.cgi_start_fail"), message)
        self._update_cgi_info()

    def start_cgi(self) -> None:
        try:
            started = self._work_start_cgi()
        except Exception as exc:  # noqa: BLE001
            self._fail_start_cgi(str(exc))
            return
        self._apply_start_cgi(started)

    def _work_stop_cgi(self) -> None:
        self.cgi.stop_all()

    def _apply_stop_cgi(self, _payload: object = None) -> None:
        self._update_cgi_info()
        self._status(i18n.tr("site.msg.cgi_stopped"))

    def _fail_stop_cgi(self, message: str) -> None:
        _err(self, i18n.tr("site.msg.cgi_stop_fail"), message)
        self._update_cgi_info()

    def stop_cgi(self) -> None:
        try:
            self._work_stop_cgi()
        except Exception as exc:  # noqa: BLE001
            _err(self, i18n.tr("site.msg.cgi_stop_fail"), exc)
        self._update_cgi_info()
        self._status(i18n.tr("site.msg.cgi_stopped"))

    def _on_start_cgi_clicked(self) -> None:
        self.busy_run(
            i18n.tr("busy.cgi_start"),
            self._work_start_cgi,
            apply=self._apply_start_cgi,
            on_error=self._fail_start_cgi,
            buttons=tuple(btn for _key, btn in self._cgi_btns),
        )

    def _on_restart_cgi_clicked(self) -> None:
        self.busy_run(
            i18n.tr("busy.cgi_restart"),
            self._work_restart_cgi,
            apply=self._apply_restart_cgi,
            on_error=self._fail_restart_cgi,
            buttons=tuple(btn for _key, btn in self._cgi_btns),
        )

    def _on_stop_cgi_clicked(self) -> None:
        self.busy_run(
            i18n.tr("busy.cgi_stop"),
            self._work_stop_cgi,
            apply=self._apply_stop_cgi,
            on_error=self._fail_stop_cgi,
            buttons=tuple(btn for _key, btn in self._cgi_btns),
        )

    # ---------- 站点增删改 / 保存配置的按钮槽（带 loading） ----------

    def _on_add_clicked(self) -> None:
        self.busy_sync(i18n.tr("busy.site_apply"), self.add, buttons=(self._add_btn,))

    def _on_edit_clicked(self, *_args) -> None:
        self.busy_sync(i18n.tr("busy.site_apply"), self.edit, buttons=(self._edit_btn,))

    def _on_remove_clicked(self) -> None:
        self.busy_sync(i18n.tr("busy.site_apply"), self.remove, buttons=(self._del_btn,))

    def _on_save_conf_clicked(self) -> None:
        self.busy_sync(
            i18n.tr("busy.site_save_conf"),
            self.save_conf,
            buttons=(self._save_conf_btn,),
            overlay=False,
        )


def _group_label(text: str) -> QLabel:
    """控件分组的小标题。"""
    label = QLabel(text)
    label.setStyleSheet("color: #888; font-weight: 600;")
    return label


def _err(parent, title: str, exc: Exception) -> None:
    QMessageBox.critical(parent, title, str(exc))
