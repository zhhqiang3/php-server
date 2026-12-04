"""PHP 页 GUI：版本列表、切换、扩展状态。"""

from __future__ import annotations

import pytest

pytest.importorskip("PyQt6")

from core.php_manager import PHPManager  # noqa: E402
from gui.php_page import PhpPage  # noqa: E402


@pytest.fixture()
def page(qapp, sandbox, fake_php):
    return PhpPage()


def test_installed_versions_listed(qapp, sandbox, fake_php, page):
    page.refresh()
    assert page.list.rowCount() == 2
    names = {page.list.item(r, 0).text() for r in range(page.list.rowCount())}
    assert names == {"8.3.36", "8.4.27"}


def test_active_label(qapp, sandbox, fake_php, page):
    page.refresh()
    assert "当前版本" in page.active.text()


def test_major_combo_populated(qapp, sandbox, fake_php, page):
    page.refresh()
    assert page.major.count() >= 1


def test_select_version_shows_extensions(qapp, sandbox, fake_php, page):
    page.refresh()
    page.list.selectRow(0)
    page._load_detail()
    assert page.detail_title.text().startswith("PHP ")
    assert page.ext_table.rowCount() > 0


def test_use_switches_active_version(qapp, sandbox, fake_php, page, stub_window):
    page.refresh()
    page.list.selectRow(0)
    version = page.list.item(0, 0).text()
    page.use()
    assert PHPManager().active() == version
    assert stub_window.statusBar().messages  # 状态栏提示


def test_click_version_number_switches(qapp, sandbox, fake_php, page, stub_window):
    """点版本号列即切换；当前版本行变粗体且行内按钮禁用。"""
    from PyQt6.QtWidgets import QPushButton

    page.refresh()
    row = 1
    target = page.list.item(row, 0).text()
    assert page.list.item(row, 0).font().underline(), "未选中的版本号应显示为可点链接"

    page.list.cellClicked.emit(row, 0)
    assert PHPManager().active() == target
    assert page.active.text().endswith(target)

    active_row = next(
        r for r in range(page.list.rowCount())
        if page.list.item(r, 0).text() == target
    )
    assert page.list.item(active_row, 0).font().bold()
    ops = [
        b for b in page.list.cellWidget(active_row, 5).findChildren(QPushButton)
        if b.text() == "启用"
    ]
    assert ops and not ops[0].isEnabled(), "当前版本的「启用」应禁用"

    # 点其它列只查看扩展，不应误切当前版本
    other_row = next(
        r for r in range(page.list.rowCount())
        if page.list.item(r, 0).text() != target
    )
    page.list.cellClicked.emit(other_row, 3)
    assert PHPManager().active() == target


def test_extension_states_rendered(qapp, sandbox, fake_php, page):
    page.refresh()
    page.list.selectRow(0)
    page._load_detail()
    states = {
        page.ext_table.item(r, 0).text(): page.ext_table.item(r, 1).text()
        for r in range(page.ext_table.rowCount())
    }
    assert "curl" in states
    assert states["curl"] in ("已启用", "未启用")


def test_remove_site_version_removes(qapp, sandbox, fake_php, page):
    page.refresh()
    page.list.selectRow(0)
    version = page.list.item(0, 0).text()
    page.remove()
    assert version not in PHPManager().installed()
    assert page.list.rowCount() == 1


def test_view_ini_emits_version(qapp, sandbox, fake_php, page):
    """点「查看配置」应发出带版本号的信号。"""
    page.refresh()
    page.list.selectRow(0)
    version = page.list.item(0, 0).text()
    got = []
    page.view_ini_requested.connect(lambda v: got.append(v))
    page.view_ini()
    assert got == [version]


def test_view_ini_without_selection(qapp, sandbox, fake_php, page):
    got = []
    page.view_ini_requested.connect(lambda v: got.append(v))
    page.list.setCurrentCell(-1, -1)
    page.view_ini()
    assert got == []


def test_remove_failure_does_not_report_deleted(
    qapp, sandbox, fake_php, page, monkeypatch, stub_window
):
    """WinError 5 失败时不能广播「已删除」，也不能改动列表状态。"""
    from core import events

    page.refresh()
    page.list.selectRow(0)
    version = page.list.item(0, 0).text()
    before = len(events.history())

    def boom(_version):
        raise OSError("[WinError 5] 拒绝访问: 'brotlicommon.dll'")

    monkeypatch.setattr(page.mgr, "remove", boom)
    page.remove()

    added = events.history()[before:]
    assert any(e["level"] == "ERROR" and "失败" in e["message"] for e in added)
    assert not any("已删除" in e["message"] for e in added), "失败却广播了删除成功"
    listed = {page.list.item(r, 0).text() for r in range(page.list.rowCount())}
    assert version in listed


def test_prune_button_noop_when_every_major_is_latest(
    qapp, sandbox, fake_php, page, stub_window
):
    assert page.prune_btn.text() == "清理旧版"
    before = page.mgr.installed()
    page.prune_old_versions()  # 8.3.36 / 8.4.27 分属不同主版本
    assert page.mgr.installed() == before


def test_install_finished_auto_prunes_old_patch(
    qapp, sandbox, fake_php, page, monkeypatch, stub_window
):
    import gui.php_page as pp
    from core import events

    monkeypatch.setattr(
        pp, "prune",
        lambda **kw: [{
            "status": "已清理", "old": "8.4.27", "new": "8.4.28", "stopped": [],
        }],
    )
    before = len(events.history())
    page._finished("8.4.28")
    assert any("已清理" in e["message"] for e in events.history()[before:])


def test_remove_success_event_reports_stopped_processes(
    qapp, sandbox, fake_php, page, monkeypatch, stub_window
):
    from core import events

    page.refresh()
    page.list.selectRow(0)
    before = len(events.history())
    monkeypatch.setattr(page.mgr, "remove", lambda _version: [101, 102])
    page.remove()

    added = events.history()[before:]
    assert any(
        e["level"] == "WARN" and "已删除" in e["message"] and "2 个 php-cgi" in e["message"]
        for e in added
    )


def test_install_latest_switches_active_version(
    qapp, sandbox, fake_php, page, monkeypatch
):
    page.mgr.use("8.3.36")
    monkeypatch.setattr(page.mgr, "install_latest", lambda major, progress=None, cancel=None: "8.4.27")
    ver = page._install_latest("8.4", None, None)
    assert ver == "8.4.27"
    assert page.mgr.active() == "8.4.27"

