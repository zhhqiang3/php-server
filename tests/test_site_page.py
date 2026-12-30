"""站点页 GUI：列表、配置编辑、php-cgi 启停/重启。"""

from __future__ import annotations

import pytest

pytest.importorskip("PyQt6")

from core.site_manager import SiteManager  # noqa: E402
from gui.site_page import SitePage  # noqa: E402


@pytest.fixture()
def hosts_file(tmp_path):
    """给 hosts 管理器一个临时文件，别动真的系统 hosts。"""
    p = tmp_path / "hosts"
    p.write_text("127.0.0.1 localhost\n", encoding="utf-8")
    from core.paths import save_config

    save_config({"hosts": {"path": str(p)}})
    return p


@pytest.fixture()
def page(qapp, sandbox, fake_php, monkeypatch):
    """造一个站点页，CgiManager 用假的，Nginx 用假的。"""
    import core.cgi_manager as cm

    calls: list = []
    nginx_running = {"value": False}

    class FakeCgi:
        def cleanup_stale(self):
            calls.append("cleanup_stale")

        def start_site(self, site):
            calls.append(("start_site", site["name"]))
            return (site.get("php", ""), 32903)

        def sync_all(self):
            calls.append("sync_all")
            return [("8.3.36", 32903)]

        def restart_all(self):
            calls.append("restart_all")
            return [("8.3.36", 32903)]

        def stop_all(self):
            calls.append("stop_all")

        def running_ports(self):
            return [("8.3.36", 32903)]

    class FakeNginx:
        def running(self):
            return nginx_running["value"]

        def start(self):
            calls.append("nginx_start")

        def stop(self):
            calls.append("nginx_stop")

        def reload(self):
            calls.append("nginx_reload")

        def test_config(self):
            return "ok"

    monkeypatch.setattr(cm, "CgiManager", FakeCgi)

    from core.nginx_manager import NginxManager

    monkeypatch.setattr(NginxManager, "__init__", lambda self: None)
    monkeypatch.setattr(NginxManager, "running", lambda self: nginx_running["value"])
    monkeypatch.setattr(NginxManager, "start", lambda self: calls.append("nginx_start"))
    monkeypatch.setattr(NginxManager, "stop", lambda self: calls.append("nginx_stop"))
    monkeypatch.setattr(NginxManager, "reload", lambda self: calls.append("nginx_reload"))
    monkeypatch.setattr(NginxManager, "test_config", lambda self: "ok")

    widget = SitePage.__new__(SitePage)
    # SitePage.__init__ 会创建真实的 SiteManager / NginxManager，手工装配更可控
    from PyQt6.QtWidgets import QWidget

    QWidget.__init__(widget)
    widget.php = __import__("core.php_manager", fromlist=["PHPManager"]).PHPManager()
    widget.sites = SiteManager()
    widget.nginx = NginxManager()
    widget.cgi = FakeCgi()
    widget.calls = calls
    widget.nginx_running = nginx_running
    return widget


def _build_ui(page):
    """最小化地搭出站点页需要的控件（跳过 __init__ 里的网络/进程调用）。"""
    from PyQt6.QtWidgets import (
        QAbstractItemView,
        QCheckBox,
        QLabel,
        QLineEdit,
        QPushButton,
        QTableWidget,
        QTextEdit,
        QVBoxLayout,
        QWidget,
    )
    from gui.site_page import COL_NAME

    page._sort_col = COL_NAME
    page._sort_desc = False
    page.table = QTableWidget(0, 7)
    page.table.setHorizontalHeaderLabels(page._header_labels())
    page.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    page.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    page.table.horizontalHeader().sectionClicked.connect(page._on_header_clicked)
    page.table.itemSelectionChanged.connect(page._load_selected)
    page.search = QLineEdit()
    page.count_badge = QLabel()
    page.detail_rows = {k: QLabel() for k in ("host", "port", "root", "php", "created_at", "cgi")}
    page.detail_badge = QLabel()
    page.detail_box = QWidget()
    page.conf = QTextEdit()
    page.conf_title = QLabel()
    page.cgi_check = QCheckBox()
    page.cgi_check.setChecked(True)
    page.cgi_info = QLabel()
    page.toggle_btn = QPushButton("启动 Nginx")
    layout = QVBoxLayout(page)
    layout.addWidget(page.table)

    # 页面独立于 MainWindow 时 self.window() 拿不到状态栏，用桩代替
    class _StatusBar:
        def showMessage(self, *args):
            pass

    class _Window:
        def statusBar(self):
            return _StatusBar()

    page.window = lambda: _Window()
    page.refresh()


def test_table_shows_fastcgi_port(qapp, sandbox, fake_php, page):
    _build_ui(page)
    page.sites.add("s1", "a.local", 8080, str(sandbox / "w1"), "8.3.36")
    page.sites.add("s2", "b.local", 8081, str(sandbox / "w2"), "8.4.27")
    page.refresh()
    assert page.table.rowCount() == 2
    texts = [page.table.item(r, 5).text() for r in range(2)]
    assert "127.0.0.1:32903" in texts
    assert "127.0.0.1:32904" in texts


def test_sync_conf_fields_updates_cgi_port(qapp, sandbox, fake_php, page):
    _build_ui(page)
    page.sites.add("s1", "a.local", 8080, str(sandbox / "w1"), "8.3.36")
    page.sites.update("s1", php_version="8.4.27")
    page._sync_conf_fields("s1")
    text = page.sites.read_conf("s1")
    assert "fastcgi_pass 127.0.0.1:32904" in text
    assert "# php version: 8.4.27" in text


def test_start_cgi_starts_all_sites(qapp, sandbox, fake_php, page):
    _build_ui(page)
    page.sites.add("s1", "a.local", 8080, str(sandbox / "w1"), "8.3.36")
    page.sites.add("s2", "b.local", 8081, str(sandbox / "w2"), "8.4.27")
    page.start_cgi()
    assert "cleanup_stale" in page.calls
    assert "sync_all" in page.calls


def test_restart_cgi_calls_restart_all(qapp, sandbox, fake_php, page):
    _build_ui(page)
    page.sites.add("s1", "a.local", 8080, str(sandbox / "w1"), "8.3.36")
    page.restart_cgi()
    assert "restart_all" in page.calls


def test_stop_cgi_calls_stop_all(qapp, sandbox, fake_php, page):
    _build_ui(page)
    page.sites.add("s1", "a.local", 8080, str(sandbox / "w1"), "8.3.36")
    page.stop_cgi()
    assert "stop_all" in page.calls


def test_nginx_start_also_starts_cgi(qapp, sandbox, fake_php, page):
    _build_ui(page)
    page.sites.add("s1", "a.local", 8080, str(sandbox / "w1"), "8.3.36")
    page.start()
    assert "cleanup_stale" in page.calls
    assert "sync_all" in page.calls
    assert "nginx_start" in page.calls


def test_nginx_reload_syncs_cgi(qapp, sandbox, fake_php, page):
    _build_ui(page)
    page.sites.add("s1", "a.local", 8080, str(sandbox / "w1"), "8.3.36")
    page.reload()
    assert "nginx_reload" in page.calls
    assert "sync_all" in page.calls


def test_toggle_button_follows_nginx_state(qapp, sandbox, fake_php, page):
    """启动/停止共用一个按钮：未运行显示「启动」，运行中显示「停止」。"""
    _build_ui(page)
    page.nginx_running["value"] = False
    page.refresh()
    assert page.toggle_btn.text() == "启动 Nginx"

    page.nginx_running["value"] = True
    page.refresh()
    assert page.toggle_btn.text() == "停止 Nginx"
    assert page.toggle_btn.property("role") == "danger"


def test_toggle_nginx_starts_when_stopped(qapp, sandbox, fake_php, page):
    _build_ui(page)
    page.nginx_running["value"] = False
    page.calls.clear()
    page.toggle_nginx()
    assert "nginx_start" in page.calls


def test_toggle_nginx_stops_when_running(qapp, sandbox, fake_php, page):
    _build_ui(page)
    page.nginx_running["value"] = True
    page.calls.clear()
    page.toggle_nginx()
    assert "nginx_stop" in page.calls


def test_open_site_uses_browser(qapp, sandbox, fake_php, page, monkeypatch):
    opened = []
    monkeypatch.setattr("gui.site_page.webbrowser.open", lambda url: opened.append(url))
    _build_ui(page)
    page.sites.add("s1", "a.local", 8080, str(sandbox / "w1"), "8.3.36")
    page.refresh()
    page.table.selectRow(0)
    page.open_site()
    assert opened == ["http://a.local:8080/"]


def test_open_site_without_selection(qapp, sandbox, fake_php, page, monkeypatch):
    opened = []
    monkeypatch.setattr("gui.site_page.webbrowser.open", lambda url: opened.append(url))
    _build_ui(page)
    page.table.clearSelection()
    page.open_site()
    assert opened == []


def test_remove_site_cleans_hosts(qapp, sandbox, fake_php, page, hosts_file):
    _build_ui(page)
    page.sites.add("s1", "s1.local", 80, str(sandbox / "w1"), "8.3.36")
    from core.hosts_manager import HostsManager

    HostsManager().ensure("127.0.0.1", "s1.local")
    assert "s1.local" in hosts_file.read_text(encoding="utf-8")

    page.refresh()
    page.table.selectRow(0)
    page.remove()
    assert page.sites.get("s1") is None
    assert "s1.local" not in hosts_file.read_text(encoding="utf-8")


def test_apply_changes_reloads_when_nginx_running(qapp, sandbox, fake_php, page):
    """Nginx 在跑时，增删改后要立刻重载，否则新域名匹配不到 server_name。"""
    _build_ui(page)
    page.nginx_running["value"] = True
    page.sites.add("s1", "s1.local", 80, str(sandbox / "w1"), "8.3.36")
    page.calls.clear()
    page._apply_changes("站点已添加")
    assert "nginx_reload" in page.calls
    assert "sync_all" in page.calls


def test_apply_changes_skips_reload_when_nginx_stopped(qapp, sandbox, fake_php, page):
    _build_ui(page)
    page.nginx_running["value"] = False
    page.calls.clear()
    page._apply_changes("站点已添加")
    assert "nginx_reload" not in page.calls


def test_sync_conf_fields_updates_root(qapp, sandbox, fake_php, page):
    _build_ui(page)
    page.sites.add("s1", "a.local", 8080, str(sandbox / "w1"), "8.3.36")
    new_root = sandbox / "w2_new"
    new_root.mkdir()
    page.sites.update("s1", root=str(new_root))
    page._sync_conf_fields("s1")
    text = page.sites.read_conf("s1")
    assert f"root {new_root.as_posix()};" in text


def test_remove_site_keeps_hosts_when_another_site_shares_domain(
    qapp, sandbox, fake_php, page, hosts_file
):
    from core.hosts_manager import HostsManager

    _build_ui(page)
    page.sites.add("s1", "shared.local", 80, str(sandbox / "w1"), "8.3.36")
    page.sites.add("s2", "shared.local", 8080, str(sandbox / "w2"), "8.4.27")
    HostsManager().ensure("127.0.0.1", "shared.local")

    page.refresh()
    page.table.selectRow(0)
    page.remove()
    assert "shared.local" in hosts_file.read_text(encoding="utf-8")

    page.table.selectRow(0)
    page.remove()
    assert "shared.local" not in hosts_file.read_text(encoding="utf-8")


# ---------- 创建时间 / 排序 / 最近使用 ----------


def _row_names(page) -> list[str]:
    return [page.table.item(r, 0).text() for r in range(page.table.rowCount())]


def _set_time(page, name: str, **fields) -> None:
    """直接改 site.json 的时间字段，构造可控的排序用例。"""
    import json

    path = page.sites.sites_dir / name / "site.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(fields)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def test_table_shows_created_at_column(qapp, sandbox, fake_php, page):
    """列表新增「创建时间」列（显示到分钟），右侧详情显示完整时间。"""
    _build_ui(page)
    page.sites.add("s1", "a.local", 8080, str(sandbox / "w1"), "8.3.36")
    page.refresh()
    assert page.table.columnCount() == 7
    assert page.table.horizontalHeaderItem(6).text() == "创建时间"
    created = page.table.item(0, 6).text()
    assert len(created) == 16 and created[4] == "-" and created[13] == ":"
    page.table.selectRow(0)
    page._load_selected()
    detail = page.detail_rows["created_at"].text()
    assert detail.startswith(created) and len(detail) == 19


def _click_header(page, col):
    """点击表头第 col 列（触发 sectionClicked）。"""
    page.table.horizontalHeader().sectionClicked.emit(col)


def test_sort_by_created_at(qapp, sandbox, fake_php, page):
    """表头排序：默认名称升序 ▲；创建时间默认新→旧 ▼，再点切旧→新 ▲。"""
    _build_ui(page)
    for i, name in enumerate(("s1", "s2", "s3"), start=1):
        page.sites.add(name, f"{name}.local", 8080 + i, str(sandbox / f"w{i}"), "8.3.36")
    _set_time(page, "s1", created_at="2026-01-01 09:00:00")
    _set_time(page, "s2", created_at="2026-03-01 09:00:00")
    _set_time(page, "s3", created_at="2026-02-01 09:00:00")
    page.refresh()
    assert _row_names(page) == ["s1", "s2", "s3"]
    assert page.table.horizontalHeaderItem(0).text() == "名称 ▲"
    assert page.table.horizontalHeaderItem(6).text() == "创建时间"

    # 第一次点「创建时间」→ 新→旧 ▼
    _click_header(page, 6)
    assert _row_names(page) == ["s2", "s3", "s1"]
    assert page.table.horizontalHeaderItem(6).text() == "创建时间 ▼"
    assert page.table.horizontalHeaderItem(0).text() == "名称"

    # 同列再点 → 旧→新 ▲
    _click_header(page, 6)
    assert _row_names(page) == ["s1", "s3", "s2"]
    assert page.table.horizontalHeaderItem(6).text() == "创建时间 ▲"

    # 切到「名称」列 → 从升序开始
    _click_header(page, 0)
    assert _row_names(page) == ["s1", "s2", "s3"]
    assert page.table.horizontalHeaderItem(0).text() == "名称 ▲"
    assert page.table.horizontalHeaderItem(6).text() == "创建时间"


def test_sort_by_port_and_host(qapp, sandbox, fake_php, page):
    """端口升序；再点一次降序；域名列同样可点。"""
    _build_ui(page)
    page.sites.add("s1", "z.local", 9000, str(sandbox / "w1"), "8.3.36")
    page.sites.add("s2", "a.local", 8080, str(sandbox / "w2"), "8.3.36")
    page.sites.add("s3", "m.local", 8081, str(sandbox / "w3"), "8.3.36")
    _click_header(page, 2)
    assert _row_names(page) == ["s2", "s3", "s1"]
    assert page.table.horizontalHeaderItem(2).text() == "端口 ▲"
    _click_header(page, 2)
    assert _row_names(page) == ["s1", "s3", "s2"]
    assert page.table.horizontalHeaderItem(2).text() == "端口 ▼"

    _click_header(page, 1)
    assert _row_names(page) == ["s2", "s3", "s1"]
    assert page.table.horizontalHeaderItem(1).text() == "域名 ▲"


def test_sort_by_php_version_is_numeric(qapp, sandbox, fake_php, page):
    """PHP 版本按数字段比较：8.3.36 < 8.4.27，不能按字符串比较。"""
    _build_ui(page)
    page.sites.add("s1", "a.local", 8080, str(sandbox / "w1"), "8.4.27")
    page.sites.add("s2", "b.local", 8080, str(sandbox / "w2"), "8.3.36")
    _click_header(page, 3)
    assert _row_names(page) == ["s2", "s1"]
    assert page.table.horizontalHeaderItem(3).text() == "PHP 版本 ▲"


def test_header_click_keeps_selection_and_works_with_search(qapp, sandbox, fake_php, page):
    """排序后保持选中的站点；搜索过滤后表头排序仍生效。"""
    _build_ui(page)
    for i, name in enumerate(("s1", "s2", "s3"), start=1):
        page.sites.add(name, f"{name}.local", 8080 + i, str(sandbox / f"w{i}"), "8.3.36")
        _set_time(page, name, created_at=f"2026-01-0{i} 09:00:00")
    page.refresh()
    page.table.selectRow(0)
    page.refresh()
    _click_header(page, 6)
    assert _row_names(page) == ["s3", "s2", "s1"]
    assert page._selected_name() == "s1"

    page.search.setText("s2")
    page.refresh()
    assert _row_names(page) == ["s2"]
    page.search.setText("")
    page.refresh()
    assert _row_names(page) == ["s3", "s2", "s1"]


def test_open_site_marks_last_used(qapp, sandbox, fake_php, page, monkeypatch):
    opened = []
    monkeypatch.setattr("gui.site_page.webbrowser.open", lambda url: opened.append(url))
    _build_ui(page)
    page.sites.add("s1", "a.local", 8080, str(sandbox / "w1"), "8.3.36")
    page.refresh()
    page.table.selectRow(0)
    assert not page.sites.get("s1").get("last_used_at")
    page.open_site()
    assert opened == ["http://a.local:8080/"]
    assert page.sites.get("s1").get("last_used_at")


def test_open_site_by_name_opens_and_touches(qapp, sandbox, fake_php, page, monkeypatch):
    """首页按站点点 ↗：走站点页统一打开并记为最近使用。"""
    opened = []
    monkeypatch.setattr("gui.site_page.webbrowser.open", lambda url: opened.append(url))
    _build_ui(page)
    page.sites.add("s1", "a.local", 8080, str(sandbox / "w1"), "8.3.36")
    assert page.open_site_by_name("s1") is True
    assert opened == ["http://a.local:8080/"]
    assert page.sites.get("s1").get("last_used_at")
    assert page.open_site_by_name("missing") is False


def test_save_conf_marks_last_used(qapp, sandbox, fake_php, page):
    _build_ui(page)
    page.sites.add("s1", "a.local", 8080, str(sandbox / "w1"), "8.3.36")
    page.refresh()
    page.table.selectRow(0)
    page.conf.setPlainText("server {}")
    page.save_conf()
    assert page.sites.get("s1").get("last_used_at")

