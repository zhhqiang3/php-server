"""删除 PHP 版本：Windows DLL 占用（WinError 5）、只读文件与配置回退。"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pytest

from core.paths import load_config, save_config
from core.php_manager import PHPManager


@pytest.fixture()
def php(sandbox, fake_php):
    return PHPManager()


def test_remove_terminates_php_cgi_before_deleting(sandbox, fake_php, php, monkeypatch):
    """删除前必须先释放 php-cgi 加载的 DLL 句柄，否则 Windows 报拒绝访问。"""
    import core.cgi_manager as cm

    calls = []

    def fake_terminate(versions_dir, version):
        calls.append((version, (versions_dir / version).exists()))
        return [1234]

    monkeypatch.setattr(cm, "terminate_version_processes", fake_terminate)
    stopped = php.remove("8.4.27")
    assert stopped == [1234]
    assert calls == [("8.4.27", True)], "必须在目录仍存在时先停止进程"
    assert not Path(fake_php["8.4.27"]).exists()
    assert php.installed() == ["8.3.36"]


def test_remove_clears_readonly_file(sandbox, fake_php, php, monkeypatch):
    """官方 zip 偶尔带只读属性，rmtree 的 onerror 要能兜住。"""
    import core.cgi_manager as cm

    monkeypatch.setattr(cm, "_list_php_cgi", lambda: [])
    dll = Path(fake_php["8.4.27"]) / "brotlicommon.dll"
    dll.write_bytes(b"fake dll")
    os.chmod(dll, stat.S_IREAD)
    php.remove("8.4.27")
    assert not dll.exists()
    assert "8.4.27" not in php.installed()


def test_remove_active_version_falls_back_and_cleans_port(sandbox, fake_php, php, monkeypatch):
    """删掉当前版本后 active 自动回退，端口映射不能残留。"""
    import core.cgi_manager as cm

    monkeypatch.setattr(cm, "_list_php_cgi", lambda: [])
    cfg = load_config()
    cfg["php"] = {"active": "8.4.27", "cgi_ports": {"8.4.27": 32904, "8.3.36": 32903}}
    save_config(cfg)

    php.remove("8.4.27")

    php_cfg = load_config()["php"]
    assert php_cfg["active"] == "8.3.36"
    assert "8.4.27" not in php_cfg["cgi_ports"]
    assert php_cfg["cgi_ports"]["8.3.36"] == 32903


def test_version_processes_matches_exact_version_dir(sandbox, fake_php, monkeypatch):
    """按版本目录精确匹配，8.4.27 不能误伤 8.4.278 或外部 php-cgi。"""
    import core.cgi_manager as cm

    root = Path(fake_php["8.4.27"]).parent
    lines = [
        (101, str(root / "8.4.27" / "php-cgi.exe") + " -b 127.0.0.1:32904"),
        (102, str(root / "8.4.278" / "php-cgi.exe") + " -b 127.0.0.1:32905"),
        (103, r"C:\other\php-cgi.exe -b 127.0.0.1:9806"),
    ]
    monkeypatch.setattr(cm, "_list_php_cgi", lambda: lines)
    assert [pid for pid, _ in cm.version_processes(root, "8.4.27")] == [101]


@pytest.mark.skipif(sys.platform != "win32", reason="taskkill 只在 Windows 上执行")
def test_terminate_version_processes_kills_and_waits(sandbox, fake_php, monkeypatch):
    import core.cgi_manager as cm

    root = Path(fake_php["8.4.27"]).parent
    monkeypatch.setattr(
        cm,
        "_list_php_cgi",
        lambda: [(101, str(root / "8.4.27" / "php-cgi.exe") + " -b 127.0.0.1:32904")],
    )
    killed = []
    monkeypatch.setattr(cm.subprocess, "run", lambda args, **kw: killed.append(args))
    waited = []
    monkeypatch.setattr(cm, "_wait_processes_gone", lambda pids: waited.append(pids))

    assert cm.terminate_version_processes(root, "8.4.27") == [101]
    assert killed == [["taskkill", "/PID", "101", "/F"]]
    assert waited == [[101]], "杀完必须等句柄释放再返回"
