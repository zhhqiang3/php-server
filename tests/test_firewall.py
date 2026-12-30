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


@pytest.fixture(autouse=True)
def _fallback_to_named_rules(monkeypatch):
    """默认让系统规则枚举失败 → 旧用例继续走 netsh 命名规则回退路径；用例可自行覆盖。"""
    firewall.clear_cache()
    monkeypatch.setattr(firewall, "_query_allowed_programs", lambda: None)
    yield
    firewall.clear_cache()


def test_rule_name_is_stable():
    assert firewall.rule_name("C:/nginx/nginx.exe") == "LanStack nginx.exe"
    assert (
        firewall.rule_name(Path("D:/php/8.3.38/php-cgi.exe"))
        == "LanStack php-cgi.exe (8.3.38)"
    )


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


def test_has_allow_rule_matches_any_rule_pointing_to_program(monkeypatch):
    """系统里已有指向同一 exe 的任意入站允许规则（如 Windows 弹窗生成的 nginx）也算已放行。"""
    firewall.clear_cache()
    monkeypatch.setattr(firewall, "is_windows", lambda: True)
    monkeypatch.setattr(
        firewall,
        "_query_allowed_programs",
        lambda: {r"d:\program\php-server\data\nginx\nginx.exe"},
    )

    def explode(*_a, **_k):  # pragma: no cover — 枚举成功时不应回退 netsh
        raise AssertionError("枚举成功时不应调用 netsh")

    monkeypatch.setattr(firewall, "_netsh", explode)
    assert firewall.has_allow_rule(r"D:\program\php-server\data\nginx\nginx.exe") is True
    assert (
        firewall.has_allow_rule(
            r"D:\program\php-server\data\versions\7.4.33\php-cgi.exe"
        )
        is False
    )


def test_has_allow_rule_matches_case_and_slashes(monkeypatch):
    firewall.clear_cache()
    monkeypatch.setattr(firewall, "is_windows", lambda: True)
    monkeypatch.setattr(
        firewall, "_query_allowed_programs", lambda: {"d:\\nginx\\nginx.exe"}
    )
    assert firewall.has_allow_rule("D:/NGINX/nginx.exe") is True


def test_add_allow_rule_invalidates_cache(monkeypatch):
    firewall.clear_cache()
    monkeypatch.setattr(firewall, "is_windows", lambda: True)
    monkeypatch.setattr(firewall, "has_allow_rule", lambda exe: False)
    monkeypatch.setattr(firewall, "is_elevated", lambda: True)
    monkeypatch.setattr(firewall, "_netsh", lambda args, timeout=10.0: _Out(0, "确定。"))
    cleared: list[bool] = []
    monkeypatch.setattr(firewall, "clear_cache", lambda: cleared.append(True))

    assert firewall.add_allow_rule("C:/nginx/nginx.exe") == (True, "added")
    assert cleared == [True]


def test_elevation_script_contains_rule_commands():
    from pathlib import Path as _P

    script = firewall._elevation_script(
        [_P("C:/nginx/nginx.exe"), _P("D:/php/8.3.38/php-cgi.exe")]
    )
    assert "LanStack nginx.exe" in script
    assert "LanStack php-cgi.exe (8.3.38)" in script
    assert script.count("netsh advfirewall firewall add rule") == 1  # 在 foreach 里逐项执行
    assert "foreach ($it in $items)" in script
    assert "-Verb RunAs" not in script  # UAC 由启动器负责，脚本只跑 netsh


def test_add_allow_rules_uac_returns_cancelled(monkeypatch):
    monkeypatch.setattr(firewall, "is_windows", lambda: True)
    monkeypatch.setattr(firewall, "is_elevated", lambda: False)
    monkeypatch.setattr(
        firewall, "_launch_elevated_ps", lambda script, timeout=120.0: (False, "cancelled")
    )

    assert firewall.add_allow_rules_uac([Path("C:/nginx/nginx.exe")]) == (
        False,
        "cancelled",
    )


def test_add_allow_rules_uac_verifies_rules_after_elevation(monkeypatch):
    firewall.clear_cache()
    allowed: set[str] = set()
    monkeypatch.setattr(firewall, "is_windows", lambda: True)
    monkeypatch.setattr(firewall, "is_elevated", lambda: False)
    monkeypatch.setattr(firewall, "_query_allowed_programs", lambda: set(allowed))

    def fake_launch(script, timeout=120.0):
        text = script.read_text(encoding="utf-8-sig")
        assert "LanStack nginx.exe" in text
        allowed.add(r"c:\nginx\nginx.exe")
        return True, "ok"

    monkeypatch.setattr(firewall, "_launch_elevated_ps", fake_launch)

    assert firewall.add_allow_rules_uac([Path("C:/nginx/nginx.exe")]) == (True, "added")


def test_add_allow_rules_uac_fails_when_rule_still_missing(monkeypatch):
    firewall.clear_cache()
    monkeypatch.setattr(firewall, "is_windows", lambda: True)
    monkeypatch.setattr(firewall, "is_elevated", lambda: False)
    monkeypatch.setattr(firewall, "_query_allowed_programs", lambda: set())
    monkeypatch.setattr(
        firewall, "_launch_elevated_ps", lambda script, timeout=120.0: (True, "ok")
    )

    ok, status = firewall.add_allow_rules_uac([Path("C:/nginx/nginx.exe")])
    assert ok is False
    assert status.startswith("failed:")


def test_missing_targets_refreshes_snapshot_once(monkeypatch):
    calls: list[bool] = []

    def fake_paths(force=False):
        calls.append(force)
        return {"c:\\nginx\\nginx.exe"}

    firewall.clear_cache()
    monkeypatch.setattr(firewall, "is_windows", lambda: True)
    monkeypatch.setattr(firewall, "_allowed_program_paths", fake_paths)
    monkeypatch.setattr(firewall, "_query_allowed_programs", lambda: {"c:\\nginx\\nginx.exe"})
    monkeypatch.setattr(firewall, "has_allow_rule", lambda exe, force=False: str(exe).lower() == r"c:\nginx\nginx.exe")

    assert firewall.missing_targets([Path("C:/nginx/nginx.exe"), Path("D:/php/php-cgi.exe")]) == [
        Path("D:/php/php-cgi.exe")
    ]
