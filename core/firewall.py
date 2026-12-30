"""Windows 防火墙放行检测与添加（只针对本工具启动的 nginx.exe / php-cgi.exe）。

为什么需要：Windows 第一次有程序监听端口时会弹「允许访问」窗口；用户点「取消」后
每次启动都会再弹一次，看起来就像「小弹窗一直弹」。这里提供：

- ``has_allow_rule(exe)``：该程序是否已被 Windows 防火墙入站放行（只读，不改系统）。
  不只认本工具的规则名：系统里任何已启用的入站「允许」规则只要指向同一程序路径
  （例如用户在 Windows 弹窗点「允许」生成的 ``nginx`` 规则、防火墙面板手动加的规则）都算已放行。
- ``add_allow_rule(exe)``：添加放行规则（需要管理员权限，失败时返回原因，不抛异常）
- ``add_allow_rules_uac(exes)``：非管理员时弹一次 UAC，用隐藏的管理员 PowerShell 批量添加规则

规则名固定为 ``LanStack <exe 名>``（php-cgi 带版本目录，避免多版本互相覆盖），
添加前先查重，重复点击不会堆一堆同名规则。
本模块不做任何静默修改：只有用户在界面上点「一键放行」才会真正写防火墙。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

RULE_PREFIX = "LanStack"
_ALLOWED_CACHE: tuple[float, frozenset[str]] | None = None
_ALLOWED_TTL = 15.0
_UAC_CANCELLED = 1223  # ERROR_CANCELLED


def is_windows() -> bool:
    return sys.platform == "win32"


def is_elevated() -> bool:
    """当前进程是否以管理员身份运行（添加防火墙规则需要）。"""
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001 — 非 Windows 或查询失败时按无权限处理
        return False


def _norm_path(exe: str | Path) -> str:
    """统一成小写、反斜杠的绝对路径，用于跨规则名比较程序路径。"""
    try:
        return str(Path(exe)).replace("/", "\\").rstrip("\\").lower()
    except Exception:  # noqa: BLE001
        return str(exe).strip().replace("/", "\\").rstrip("\\").lower()


def rule_name(exe: str | Path) -> str:
    p = Path(exe)
    if p.name.lower() == "php-cgi.exe" and p.parent.name:
        # 每个 PHP 版本都有自己的 php-cgi.exe，名字里带版本目录避免一个规则只放行一个版本
        return f"{RULE_PREFIX} {p.name} ({p.parent.name})"
    return f"{RULE_PREFIX} {p.name}"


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


def _query_allowed_programs() -> set[str] | None:
    """只读枚举系统里已启用的入站「允许」规则指向的程序路径；查询失败返回 None。"""
    ps = (
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
        "$ErrorActionPreference='Stop';"
        "$fw=New-Object -ComObject HNetCfg.FwPolicy2;"
        "$fw.Rules | Where-Object { $_.Direction -eq 1 -and $_.Action -eq 1 "
        "-and $_.Enabled -and $_.ApplicationName } "
        "| ForEach-Object { $_.ApplicationName }"
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20.0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    return {
        _norm_path(line.strip())
        for line in (out.stdout or "").splitlines()
        if line.strip()
    }


def _allowed_program_paths(force: bool = False) -> set[str] | None:
    """带短 TTL 缓存的已放行程序路径集合；查询失败返回 None（由调用方回退旧逻辑）。"""
    global _ALLOWED_CACHE
    now = time.monotonic()
    if (
        not force
        and _ALLOWED_CACHE is not None
        and now - _ALLOWED_CACHE[0] < _ALLOWED_TTL
    ):
        return set(_ALLOWED_CACHE[1])
    programs = _query_allowed_programs()
    if programs is None:
        return None
    _ALLOWED_CACHE = (now, frozenset(programs))
    return set(programs)


def clear_cache() -> None:
    """清掉已放行程序路径缓存（添加规则后调用，让下一次检测拿到最新快照）。"""
    global _ALLOWED_CACHE
    _ALLOWED_CACHE = None


def has_allow_rule(exe: str | Path | None, *, force: bool = False) -> bool:
    """该程序是否已有入站放行规则（任一名称为准，只看是否指向这个 exe 路径）。"""
    if not exe or not is_windows():
        return False
    programs = _allowed_program_paths(force=force)
    if programs is not None:
        return _norm_path(exe) in programs
    # 枚举失败时退回旧逻辑：只看本工具命名的规则是否存在
    try:
        out = _netsh(["show", "rule", f"name={rule_name(exe)}"])
    except (OSError, subprocess.TimeoutExpired):
        return False
    return out.returncode == 0 and RULE_PREFIX in (out.stdout or "")


def add_allow_rule(exe: str | Path | None) -> tuple[bool, str]:
    """添加入站放行规则，返回 (是否已放行, 状态)。

    状态取值：``exists`` / ``added`` / ``need-admin`` / ``failed:<detail>`` / ``skipped``。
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
    clear_cache()
    return True, "added"


def missing_targets(exes: list[Path]) -> list[Path]:
    """返回还没有入站放行规则的程序列表（先刷一次系统规则快照）。"""
    _allowed_program_paths(force=True)
    return [exe for exe in exes if exe and not has_allow_rule(exe)]


# ---------- 非管理员：UAC 提权批量添加 ----------

def _ps_quote(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


def _elevation_script(targets: list[Path]) -> str:
    """生成给管理员 PowerShell 执行的脚本：先删同名旧规则再加新的入站允许规则。"""
    items = ", ".join(
        "@{ Name = " + _ps_quote(rule_name(p)) + "; Path = " + _ps_quote(str(p)) + " }"
        for p in targets
    )
    return "\r\n".join(
        [
            "$ErrorActionPreference = 'Continue'",
            "$items = @(" + items + ")",
            "$bad = 0",
            "foreach ($it in $items) {",
            "  if (-not (Test-Path -LiteralPath $it.Path)) { $bad++; continue }",
            "  & netsh advfirewall firewall delete rule name=\"$($it.Name)\" 2>$null | Out-Null",
            "  & netsh advfirewall firewall add rule name=\"$($it.Name)\" dir=in action=allow "
            "program=\"$($it.Path)\" enable=yes profile=any 2>$null | Out-Null",
            "  if ($LASTEXITCODE -ne 0) { $bad++ }",
            "}",
            "if ($bad -eq 0) { exit 0 } else { exit 2 }",
        ]
    ) + "\r\n"


def _launch_elevated_ps(script_path: Path, timeout: float = 120.0) -> tuple[bool, str]:
    """以 UAC 提权隐藏运行 PowerShell 脚本并等它结束。返回 (是否成功, 状态)。"""
    ps_cmd = (
        "$ErrorActionPreference = 'Stop'; "
        "try { "
        "$p = Start-Process -FilePath 'powershell.exe' -Verb RunAs -PassThru -Wait "
        "-WindowStyle Hidden -ErrorAction Stop "
        "-ArgumentList @('-NoProfile','-NonInteractive',"
        "'-ExecutionPolicy','Bypass','-File'," + _ps_quote(str(script_path)) + "); "
        "exit $p.ExitCode } catch { exit 1223 }"
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return False, "failed:等待管理员授权超时"
    except OSError as exc:
        return False, f"failed:{exc}"
    if out.returncode == 0:
        return True, "ok"
    if out.returncode == _UAC_CANCELLED:
        return False, "cancelled"
    detail = (out.stderr or out.stdout or "").strip().splitlines()
    tail = detail[-1] if detail else f"powershell exit {out.returncode}"
    return False, f"failed:{tail}"


def add_allow_rules_uac(exes: list[str | Path]) -> tuple[bool, str]:
    """非管理员进程：弹一次 UAC，批量给这些程序添加入站放行规则。

    返回 (是否全部放行, 状态)：``added`` / ``exists`` / ``cancelled`` / ``failed:<detail>`` / ``skipped``。
    """
    targets: list[Path] = []
    seen: set[str] = set()
    for exe in exes or []:
        if not exe:
            continue
        key = _norm_path(exe)
        if key in seen:
            continue
        seen.add(key)
        targets.append(Path(exe))
    if not targets or not is_windows():
        return False, "skipped"
    if is_elevated():
        results = [add_allow_rule(p) for p in targets]
        if all(ok for ok, _st in results):
            return True, "exists" if all(st == "exists" for _ok, st in results) else "added"
        return False, next((st for ok, st in results if not ok), "failed:unknown")
    tmpdir = Path(tempfile.mkdtemp(prefix="lanstack-fw-"))
    try:
        script = tmpdir / "allow.ps1"
        script.write_text(_elevation_script(targets), encoding="utf-8-sig")
        ok, status = _launch_elevated_ps(script)
        if not ok:
            return False, status
        clear_cache()
        programs = _allowed_program_paths(force=True)
        if programs is not None:
            missing = [p for p in targets if _norm_path(p) not in programs]
        else:
            missing = [p for p in targets if not has_allow_rule(p)]
        if not missing:
            return True, "added"
        return False, "failed:管理员执行后仍未放行"
    except OSError as exc:
        return False, f"failed:{exc}"
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)