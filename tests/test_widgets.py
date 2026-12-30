"""下载控件：进度条、取消按钮的信号接线。"""

from __future__ import annotations

import pytest

pytest.importorskip("PyQt6")

from gui.widgets import DownloadBar, DownloadTask  # noqa: E402


def test_download_task_emits_progress_and_done(qapp):
    got = []
    task = DownloadTask(lambda progress, cancel: "ok")
    task.done.connect(got.append)
    task.run()
    assert got == ["ok"]


def test_download_task_reports_failure(qapp):
    errors = []

    def boom(progress, cancel):
        raise RuntimeError("炸了")

    task = DownloadTask(boom)
    task.failed.connect(errors.append)
    task.run()
    assert errors == ["炸了"]


def test_cancel_button_calls_cancel(qapp):
    """点「取消」要真的把任务的取消标志置起来。"""
    task = DownloadTask(lambda progress, cancel: "ok")
    bar = DownloadBar()
    bar.start(task)
    bar.cancel_btn.click()
    assert task.is_cancelled() is True
    task.wait(2000)


def test_cancel_flag(qapp):
    task = DownloadTask(lambda progress, cancel: "ok")
    assert task.is_cancelled() is False
    task.cancel()
    assert task.is_cancelled() is True


def test_progress_updates_bar(qapp):
    bar = DownloadBar()
    bar.on_progress(50, 100, 1024 * 1024, 30)
    assert bar.bar.value() == 500
    assert "50.0%" in bar.bar.format()
    assert "MB/s" in bar.bar.format()


def test_progress_without_total(qapp):
    bar = DownloadBar()
    bar.on_progress(50, 0, 1024 * 1024, 0)
    assert bar.bar.maximum() == 0  # 不确定进度


def test_finished_sets_full(qapp):
    bar = DownloadBar()
    bar.on_finished()
    assert bar.bar.value() == bar.bar.maximum()
    assert bar.bar.format() == "完成"


def test_reset_clears(qapp):
    bar = DownloadBar()
    bar.reset("失败")
    assert bar.bar.value() == 0
    assert bar.bar.format() == "失败"
    assert bar.task is None


# ---------- 显隐：进度条只在下载时出现 ----------


def test_bar_hidden_by_default(qapp):
    bar = DownloadBar()
    assert bar.isHidden()


def test_start_shows_bar(qapp):
    task = DownloadTask(lambda progress, cancel: "ok")
    bar = DownloadBar()
    bar.start(task)
    assert not bar.isHidden()
    task.wait(2000)


def test_finished_hides_after_delay(qapp):
    bar = DownloadBar()
    bar.HIDE_DELAY_MS = 0
    bar.show()
    bar.on_finished()
    qapp.processEvents()
    assert bar.isHidden()


def test_reset_hides(qapp):
    bar = DownloadBar()
    bar.show()
    bar.reset("失败")
    assert bar.isHidden()


def test_failed_task_does_not_show_completed(qapp):
    def boom(progress, cancel):
        raise RuntimeError("网络错误")

    task = DownloadTask(boom)
    bar = DownloadBar()
    errors = []
    task.failed.connect(lambda msg: (errors.append(msg), bar.reset("失败")))
    bar.start(task)
    task.wait(2000)
    qapp.processEvents()
    assert errors == ["网络错误"]
    assert bar.bar.format() == "失败"
    assert bar.bar.value() == 0


def test_downloader_removes_part_file_on_cancel(tmp_path, monkeypatch):
    import core.downloader as dl

    class _FakeResp:
        headers = {"content-length": "100"}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def raise_for_status(self):
            pass

        def iter_content(self, chunk_size):
            yield b"hello"
            yield b"world"

    monkeypatch.setattr(dl.requests, "get", lambda *a, **k: _FakeResp())
    calls = {"n": 0}

    def cancel():
        calls["n"] += 1
        return calls["n"] >= 2

    dest = tmp_path / "file.zip"
    with pytest.raises(InterruptedError):
        dl.download("https://example/file.zip", dest, cancel=cancel)
    assert not dest.exists()
    assert not dest.with_name("file.zip.part").exists()



# ---------- 顶层闪现小窗口回归（无父控件 setVisible(True) 会被当成窗口） ----------


def test_page_header_children_are_not_top_level_windows(qapp):
    """PageHeader 的标题/副标题/操作区必须先挂父对象：否则副标题 setVisible(True)
    会在启动时闪现一个 2cm 大小的空白顶层窗口。"""
    from gui.ui import PageHeader

    header = PageHeader("标题", "副标题")
    assert header.title.isWindow() is False
    assert header.subtitle.isWindow() is False
    assert header.subtitle.isHidden() is False  # 在父窗口内可见（非 setVisible(False)）
    assert header.breadcrumb.isWindow() is False
    assert header.actions.isWindow() is False


def test_settings_card_shell_badge_is_not_top_level_window(qapp):
    from gui.settings_page import _card_shell

    card, _layout, title, badge_lbl = _card_shell("外观", "徽标", "blue")
    assert title.isWindow() is False
    assert badge_lbl.isWindow() is False
    assert badge_lbl.parent() is card
    assert badge_lbl.isHidden() is False


def test_home_card_children_are_not_top_level_windows(qapp):
    from gui.ui import Card

    card = Card("站点")
    card.set_badge("运行中", "green")
    card.set_dot("green")
    card.add_action(__import__("gui.ui", fromlist=["ghost"]).ghost("按钮"))
    card.add_footer(__import__("gui.ui", fromlist=["ghost"]).ghost("链接"))
    for child in (card.badge_label, card.dot_label, card.actions, card.rows_container, card.footer):
        assert child.isWindow() is False
