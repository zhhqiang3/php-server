"""首页：模块卡片信息、快捷操作委托、点卡片跳转信号。"""

from __future__ import annotations

import pytest

pytest.importorskip("PyQt6")

from gui.home_page import HomePage  # noqa: E402


@pytest.fixture()
def pages(qapp, sandbox, fake_php, monkeypatch):
    """五个真实页面 + 首页；NginxManager 用状态 dict 打桩。"""
    import core.nginx_manager as nm
    import gui.hosts_page as gui_hosts
    import gui.log_page as gui_log
    import gui.nginx_page as gui_nginx
    import gui.php_page as gui_php
    import gui.site_page as gui_site

    state = {"installed": True, "running": False}
    monkeypatch.setattr(nm.NginxManager, "running", lambda self: state["running"])
    monkeypatch.setattr(nm.NginxManager, "version", lambda self: "1.31.8")
    monkeypatch.setattr(nm.NginxManager, "installed", lambda self: state["installed"])

    php = gui_php.PhpPage()
    site = gui_site.SitePage(php.mgr)
    nginx = gui_nginx.NginxPage()
    hosts = gui_hosts.HostsPage()
    log = gui_log.LogPage()
    home = HomePage(site, php, nginx, hosts, log)
    home.state_flags = state
    return home


def test_cards_show_summary(pages):
    """卡片显示关键信息：站点数、PHP 当前版本、hosts/日志计数。"""
    pages.refresh()
    assert "0 个站点" in pages.site_card.body.text()
    assert "已安装 2 个" in pages.php_card.body.text()
    assert "条记录" in pages.hosts_card.body.text()
    assert "个日志文件" in pages.log_card.body.text()


def test_nginx_card_states(pages):
    """Nginx 卡：未装时引导文案 + 隐藏启停；已装时版本/状态 + 启停按钮。"""
    pages.state_flags["installed"] = False
    pages.refresh()
    assert "未安装" in pages.nginx_card.body.text()
    assert pages.nginx_toggle.isHidden()

    pages.state_flags["installed"] = True
    pages.state_flags["running"] = False
    pages.refresh()
    assert "1.31.8" in pages.nginx_card.body.text()
    assert "未运行" in pages.nginx_card.body.text()
    assert not pages.nginx_toggle.isHidden()
    assert pages.nginx_toggle.text() == "启动"

    pages.state_flags["running"] = True
    pages.refresh()
    assert "运行中" in pages.nginx_card.body.text()
    assert pages.nginx_toggle.text() == "停止"


def test_toggle_action_delegates(pages, monkeypatch):
    """Nginx 启停按钮委托给 site_page.toggle_nginx（它连带对齐 php-cgi）。"""
    calls = []
    monkeypatch.setattr(pages.site_page, "toggle_nginx", lambda: calls.append("toggle"))
    pages.nginx_toggle.click()
    # 按钮槽走 loading 调度：等后台任务结束再断言
    assert pages.busy_wait(), "loading 任务应在超时前结束"
    assert calls == ["toggle"]


def test_reload_and_add_actions_delegate(pages, monkeypatch):
    """站点卡「重载配置」「新增站点」分别委托给 site_page 的同名方法。"""
    calls = []
    monkeypatch.setattr(pages.site_page, "reload", lambda: calls.append("reload"))
    monkeypatch.setattr(pages.site_page, "add", lambda: calls.append("add"))
    for btn in pages.site_card.findChildren(type(pages.add_site_btn)):
        btn.click()
        assert pages.busy_wait(), "loading 任务应在超时前结束"
    assert sorted(calls) == ["add", "reload"]


def test_card_click_emits_navigate(pages):
    """点卡片发 navigate 信号并携带目标页。"""
    got = []
    pages.navigate.connect(got.append)
    pages.php_card.clicked.emit()
    pages.hosts_card.clicked.emit()
    assert got == [pages.php_page, pages.hosts_page]


# ---------- 站点卡：最近使用 ----------


def _card_rows(card) -> list[list[str]]:
    from PyQt6.QtWidgets import QLabel

    rows = []
    for i in range(card.rows_layout.count()):
        widget = card.rows_layout.itemAt(i).widget()
        if widget is not None:
            rows.append([lbl.text() for lbl in widget.findChildren(QLabel)])
    return rows


def _write_meta(sites, name: str, **fields) -> None:
    import json

    path = sites.sites_dir / name / "site.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(fields)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def test_site_card_lists_recently_used_sites(pages, sandbox):
    """首页站点卡按最近使用排序：用过的排前，没用过的按创建时间兜底，最多 3 个。"""
    sites = pages.site_page.sites
    for i, name in enumerate(("s1", "s2", "s3", "s4"), start=1):
        sites.add(name, f"{name}.local", 8080 + i, str(sandbox / f"w{i}"), "8.3.36")
        _write_meta(sites, name, created_at=f"2026-01-0{i} 09:00:00")
    sites.touch("s1", when="2026-12-29 10:00:00")
    sites.touch("s3", when="2026-12-30 12:00:00")

    pages.refresh()
    rows = _card_rows(pages.site_card)
    assert len(rows) == 3
    assert any("s3.local" in t for t in rows[0])
    assert any("s1.local" in t for t in rows[1])
    assert any("s4.local" in t for t in rows[2])
    assert any("最近使用 12-30 12:00" in t for t in rows[0])
    assert not any("最近使用" in t for t in rows[2])


def test_home_open_link_marks_site_used_and_reorders(pages, sandbox, monkeypatch):
    """首页点 ↗ 打开站点后记为最近使用，并立刻排到卡片第一行。"""
    sites = pages.site_page.sites
    for i, name in enumerate(("s1", "s2"), start=1):
        sites.add(name, f"{name}.local", 8080 + i, str(sandbox / f"w{i}"), "8.3.36")
        _write_meta(sites, name, created_at=f"2026-01-0{i} 09:00:00")
    opened = []
    monkeypatch.setattr("gui.site_page.webbrowser.open", lambda url: opened.append(url))

    pages._open_site_link("s2")
    assert opened == ["http://s2.local:8082/"]
    assert sites.get("s2").get("last_used_at")
    rows = _card_rows(pages.site_card)
    assert any("s2.local" in t for t in rows[0])


# ---------- 防火墙一键放行 ----------


def test_firewall_work_elevates_when_not_admin(pages, monkeypatch):
    """非管理员点一键放行：弹 UAC 批量添加，成功则返回全部 added。"""
    from pathlib import Path

    from core import firewall

    targets = [Path("C:/nginx/nginx.exe"), Path("D:/php/8.3.38/php-cgi.exe")]
    monkeypatch.setattr(pages, "firewall_targets", lambda: targets)
    monkeypatch.setattr(
        firewall,
        "add_allow_rule",
        lambda exe: (False, "need-admin"),
    )
    seen: list[list[str]] = []

    def fake_uac(exes):
        seen.append([str(e) for e in exes])
        return True, "added"

    monkeypatch.setattr(firewall, "add_allow_rules_uac", fake_uac)

    results = pages._work_firewall_allow()
    assert seen == [[str(p) for p in targets]]
    assert results == [(True, "added"), (True, "added")]


def test_firewall_work_reports_cancelled_uac(pages, monkeypatch):
    from pathlib import Path

    from core import firewall

    monkeypatch.setattr(pages, "firewall_targets", lambda: [Path("C:/nginx/nginx.exe")])
    monkeypatch.setattr(firewall, "add_allow_rule", lambda exe: (False, "need-admin"))
    monkeypatch.setattr(firewall, "add_allow_rules_uac", lambda exes: (False, "cancelled"))

    assert pages._work_firewall_allow() == [(False, "cancelled")]


def test_firewall_apply_cancelled_shows_dialog_and_keeps_banner(pages, monkeypatch):
    import gui.home_page as gui_home

    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        gui_home.QMessageBox,
        "information",
        lambda parent, title, text, *a, **k: shown.append((title, text)),
    )
    pages.set_firewall_notice(True)

    pages._apply_firewall_allow([(False, "cancelled")])

    assert len(shown) == 1 and "取消" in shown[0][1]
    assert pages.firewall_banner.isHidden() is False


def test_firewall_apply_added_hides_banner_without_dialog(pages, monkeypatch):
    import gui.home_page as gui_home

    called: list[str] = []
    monkeypatch.setattr(
        gui_home.QMessageBox,
        "information",
        lambda *a, **k: called.append("info"),
    )
    monkeypatch.setattr(
        gui_home.QMessageBox,
        "warning",
        lambda *a, **k: called.append("warn"),
    )
    pages.set_firewall_notice(True)

    pages._apply_firewall_allow([(True, "added"), (True, "exists")])

    assert pages.firewall_banner.isHidden() is True
    assert called == []


def test_firewall_apply_exists_shows_dialog(pages, monkeypatch):
    """规则已存在时给弹窗反馈，不再只有状态栏一闪而过。"""
    import gui.home_page as gui_home

    shown: list[str] = []
    monkeypatch.setattr(
        gui_home.QMessageBox,
        "information",
        lambda parent, title, text, *a, **k: shown.append(text),
    )
    pages.set_firewall_notice(True)

    pages._apply_firewall_allow([(True, "exists")])

    assert len(shown) == 1 and "已存在" in shown[0]
    assert pages.firewall_banner.isHidden() is True
