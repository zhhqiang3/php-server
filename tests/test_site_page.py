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

    page.table = QTableWidget(0, 6)
    page.table.setHorizontalHeaderLabels(["名称", "域名", "端口", "PHP 版本", "状态", "fastcgi"])
    page.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    page.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    page.table.itemSelectionChanged.connect(page._load_selected)
    page.search = QLineEdit()
    page.count_badge = QLabel()
    page.detail_rows = {k: QLabel() for k in ("host", "port", "root", "php", "cgi")}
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

