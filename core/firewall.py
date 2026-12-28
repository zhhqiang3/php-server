"""Windows 防火墙放行检测与添加（只针对本工具启动的 nginx.exe / php-cgi.exe）。

为什么需要：Windows 第一次有程序监听端口时会弹「允许访问」窗口；用户点「取消」后
每次启动都会再弹一次，看起来就像「小弹窗一直弹」。这里提供：

- ``has_allow_rule(exe)``：该程序是否已有本工具添加的入站放行规则（只读，不改系统）
- ``add_allow_rule(exe)``：添加放行规则（需要管理员权限，失败时返回原因，不抛异常）

规则名固定为 ``LanStack <exe 名>``，添加前先查重，重复点击不会堆一堆同名规则。
本模块不做任何静默修改：只有用户在界面上点「一键放行」才会真正写防火墙。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

RULE_PREFIX = "LanStack"


def is_windows() -> bool:
    return sys.platform == "win32"


def is_elevated() -> bool:
    """当前进程是否以管理员身份运行（添加防火墙规则需要）。"""
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001 — 非 Windows 或查询失败时按无权限处理
        return False


def rule_name(exe: str | Path) -> str:
    return f"{RULE_PREFIX} {Path(exe).name}"


def _netsh(args: list[str], timeout: float = 10.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["netsh", "advfirewall", "firewall", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def has_allow_rule(exe: str | Path | None) -> bool:
    """该程序是否已有本工具添加的入站放行规则。"""
    if not exe or not is_windows():
        return False
    try:
        out = _netsh(["show", "rule", f"name={rule_name(exe)}"])
    except (OSError, subprocess.TimeoutExpired):
        return False
    return out.returncode == 0 and RULE_PREFIX in (out.stdout or "")


def add_allow_rule(exe: str | Path | None) -> tuple[bool, str]:
    """添加入站放行规则，返回 (是否已放行, 状态)。

    状态取值：``exists`` / ``added`` / ``need-admin`` / ``failed`` / ``skipped``。
    """
    if not exe:
        return False, "skipped"
    if not is_windows():
        return False, "skipped"
    if has_allow_rule(exe):
        return True, "exists"
    if not is_elevated():
        return False, "need-admin"
    try:
        out = _netsh(
            [
                "add",
                "rule",
                f"name={rule_name(exe)}",
                "dir=in",
                "action=allow",
                f"program={Path(exe)}",
                "enable=yes",
                "profile=any",
            ]
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"failed:{exc}"
    if out.returncode != 0:
        detail = (out.stderr or out.stdout or "").strip() or f"netsh exit {out.returncode}"
        return False, f"failed:{detail}"
    return True, "added"


def missing_targets(exes: list[Path]) -> list[Path]:
    """返回还没有放行规则的程序列表。"""
    return [exe for exe in exes if exe and not has_allow_rule(exe)]
