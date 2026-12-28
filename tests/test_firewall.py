"""防火墙放行检测：只读查规则、添加规则需要管理员权限、重复添加先查重。"""

from __future__ import annotations

from pathlib import Path

import pytest

from core import firewall


class _Out:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_rule_name_is_stable():
    assert firewall.rule_name("C:/nginx/nginx.exe") == "LanStack nginx.exe"
    assert firewall.rule_name(Path("D:/php/php-cgi.exe")) == "LanStack php-cgi.exe"


def test_has_allow_rule_true_when_rule_exists(monkeypatch):
    calls: list[list[str]] = []

    def fake_netsh(args, timeout=10.0):
        calls.append(args)
        return _Out(0, "规则名称: LanStack nginx.exe\n")

    monkeypatch.setattr(firewall, "is_windows", lambda: True)
    monkeypatch.setattr(firewall, "_netsh", fake_netsh)

    assert firewall.has_allow_rule("C:/nginx/nginx.exe") is True
    assert calls == [["show", "rule", "name=LanStack nginx.exe"]]


def test_has_allow_rule_false_when_missing(monkeypatch):
    monkeypatch.setattr(firewall, "is_windows", lambda: True)
    monkeypatch.setattr(firewall, "_netsh", lambda args, timeout=10.0: _Out(1, "没有规则"))

    assert firewall.has_allow_rule("C:/nginx/nginx.exe") is False


def test_has_allow_rule_false_without_exe(monkeypatch):
    monkeypatch.setattr(firewall, "is_windows", lambda: True)
    assert firewall.has_allow_rule(None) is False


def test_add_allow_rule_requires_admin(monkeypatch):
    monkeypatch.setattr(firewall, "is_windows", lambda: True)
    monkeypatch.setattr(firewall, "has_allow_rule", lambda exe: False)
    monkeypatch.setattr(firewall, "is_elevated", lambda: False)

    assert firewall.add_allow_rule("C:/nginx/nginx.exe") == (False, "need-admin")


def test_add_allow_rule_skips_when_exists(monkeypatch):
    monkeypatch.setattr(firewall, "is_windows", lambda: True)
    monkeypatch.setattr(firewall, "has_allow_rule", lambda exe: True)
    monkeypatch.setattr(firewall, "is_elevated", lambda: True)

    assert firewall.add_allow_rule("C:/nginx/nginx.exe") == (True, "exists")


def test_add_allow_rule_writes_inbound_rule(monkeypatch):
    calls: list[list[str]] = []

    def fake_netsh(args, timeout=10.0):
        calls.append(args)
        return _Out(0, "确定。")

    monkeypatch.setattr(firewall, "is_windows", lambda: True)
    monkeypatch.setattr(firewall, "has_allow_rule", lambda exe: False)
    monkeypatch.setattr(firewall, "is_elevated", lambda: True)
    monkeypatch.setattr(firewall, "_netsh", fake_netsh)

    ok, status = firewall.add_allow_rule("C:/nginx/nginx.exe")
    assert (ok, status) == (True, "added")
    args = calls[0]
    assert args[0] == "add" and args[1] == "rule"
    assert "dir=in" in args and "action=allow" in args
    assert any(a.startswith("program=") and a.endswith("nginx.exe") for a in args)


def test_add_allow_rule_reports_netsh_failure(monkeypatch):
    monkeypatch.setattr(firewall, "is_windows", lambda: True)
    monkeypatch.setattr(firewall, "has_allow_rule", lambda exe: False)
    monkeypatch.setattr(firewall, "is_elevated", lambda: True)
    monkeypatch.setattr(
        firewall, "_netsh", lambda args, timeout=10.0: _Out(1, "", "拒绝访问")
    )

    ok, status = firewall.add_allow_rule("C:/nginx/nginx.exe")
    assert ok is False
    assert status.startswith("failed:") and "拒绝访问" in status


def test_add_allow_rule_skipped_on_non_windows(monkeypatch):
    monkeypatch.setattr(firewall, "is_windows", lambda: False)
    assert firewall.add_allow_rule("C:/nginx/nginx.exe") == (False, "skipped")


def test_missing_targets_filters_allowed(monkeypatch):
    nginx = Path("C:/nginx/nginx.exe")
    cgi = Path("D:/php/php-cgi.exe")
    allowed = {str(nginx)}

    monkeypatch.setattr(firewall, "has_allow_rule", lambda exe: str(exe) in allowed)

    assert firewall.missing_targets([nginx, cgi]) == [cgi]


def test_non_windows_is_inert(monkeypatch):
    """非 Windows 上只读检测直接返回 False，不碰 netsh。"""
    monkeypatch.setattr(firewall, "is_windows", lambda: False)

    def explode(*_a, **_k):  # pragma: no cover — 不应被调用
        raise AssertionError("非 Windows 不应调用 netsh")

    monkeypatch.setattr(firewall, "_netsh", explode)
    assert firewall.has_allow_rule("C:/nginx/nginx.exe") is False
    assert firewall.add_allow_rule("C:/nginx/nginx.exe") == (False, "skipped")
    assert isinstance(firewall.is_elevated(), bool)
