"""日志页 GUI：扫描、读取、复制、清空、刷新间隔持久化。"""

from __future__ import annotations

import pytest

pytest.importorskip("PyQt6")

from core.log_manager import LogFile, nginx_logs, php_log_hint, php_logs  # noqa: E402
from core.paths import load_config, save_config  # noqa: E402
from gui.log_page import DEFAULT_INTERVAL, LogPage  # noqa: E402


@pytest.fixture()
def page(qapp, sandbox, fake_php):
    return LogPage()


def test_logfile_missing_file_message(tmp_path):
    lf = LogFile("x", tmp_path / "nope.log")
    assert "文件不存在" in lf.read()


def test_logfile_reads_tail(tmp_path):
    p = tmp_path / "a.log"
    p.write_text("line\n" * 100, encoding="utf-8")
    lf = LogFile("x", p)
    text = lf.read(max_bytes=100)
    assert "仅显示最后" in text
    assert text.strip().endswith("line")


def test_logfile_trims_partial_first_line(tmp_path):
    p = tmp_path / "a.log"
    p.write_text("x" * 50 + "\n完整行\n", encoding="utf-8")
    lf = LogFile("x", p)
    text = lf.read(max_bytes=60)
    assert text.splitlines()[-1] == "完整行"


def test_nginx_logs_always_has_error_and_access(sandbox):
    labels = [l.label for l in nginx_logs()]
    assert "Nginx 错误日志" in labels
    assert "Nginx 访问日志" in labels


def test_php_logs_empty_without_error_log(sandbox, fake_php):
    assert php_logs("8.3.36") == []
    assert php_log_hint("8.3.36")  # 没配 error_log 应有提示


def test_page_lists_logs(qapp, sandbox, fake_php, page):
    page.rescan()
    assert page.source.count() >= 2


def test_page_load_shows_content(qapp, sandbox, fake_php, page, tmp_path):
    err = tmp_path / "data" / "nginx" / "logs" / "error.log"
    err.parent.mkdir(parents=True, exist_ok=True)
    err.write_text("boom\n", encoding="utf-8")
    page.rescan()
    page.source.setCurrentIndex(0)
    page.load()
    assert "boom" in page.text.toPlainText()


def test_copy_all_uses_clipboard(qapp, sandbox, fake_php, page, tmp_path):
    err = tmp_path / "data" / "nginx" / "logs" / "error.log"
    err.parent.mkdir(parents=True, exist_ok=True)
    err.write_text("copyme\n", encoding="utf-8")
    page.rescan()
    page.source.setCurrentIndex(0)
    page.copy_all()
    from PyQt6.QtWidgets import QApplication

    assert "copyme" in QApplication.clipboard().text()
    assert "已复制" in page.hint.text()


def test_clear_log_empties_file(qapp, sandbox, fake_php, page, tmp_path):
    err = tmp_path / "data" / "nginx" / "logs" / "error.log"
    err.parent.mkdir(parents=True, exist_ok=True)
    err.write_text("boom\n", encoding="utf-8")
    page.rescan()
    page.source.setCurrentIndex(0)
    page.clear_log()
    assert err.stat().st_size == 0


# ---------- 自动刷新间隔：默认 15 秒，改动写入配置缓存 ----------


def test_default_interval_is_15_seconds(qapp, sandbox, fake_php, page):
    assert DEFAULT_INTERVAL == 15
    assert page.interval.value() == 15


def test_interval_change_is_written_to_config(qapp, sandbox, fake_php, page):
    page.interval.setValue(30)
    assert load_config()["ui"]["log_refresh_interval"] == 30
    assert "30" in page.hint.text()


def test_interval_restored_from_config(qapp, sandbox, fake_php):
    save_config({"ui": {"log_refresh_interval": 42}})
    page = LogPage()
    assert page.interval.value() == 42


def test_invalid_interval_falls_back_to_default(qapp, sandbox, fake_php):
    save_config({"ui": {"log_refresh_interval": "abc"}})
    page = LogPage()
    assert page.interval.value() == DEFAULT_INTERVAL


def test_interval_clamped_to_range(qapp, sandbox, fake_php):
    save_config({"ui": {"log_refresh_interval": 9999}})
    page = LogPage()
    assert page.interval.value() == page.interval.maximum()


def test_timer_idle_while_page_hidden(qapp, sandbox, fake_php, page):
    """日志页藏在后台标签时不轮询，显示出来才开始按间隔刷新。"""
    assert page.timer.isActive() is False
    page.show()
    assert page.timer.isActive() is True
    assert page.timer.interval() == page.interval.value() * 1000
    page.hide()
    assert page.timer.isActive() is False
