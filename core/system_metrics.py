"""系统 / 进程指标采集：给首页命令条和 Nginx 状态卡提供真实数据。

设计稿里的 CPU 4.2%、MEM 1.1GB、PID 12480、已运行 3 天 4 小时都是示意值，
这里只用标准库 ctypes 调 Windows API 取真值；非 Windows 或取不到时返回 None，
由 UI 决定隐藏对应指标，绝不显示编造的数字。
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from datetime import datetime, timedelta


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


# GetSystemTimes 返回的是自开机以来的累计值，必须两次采样做差才是瞬时占用
_last_times: tuple[int, int, int] | None = None


def _filetime_value(ft: _FILETIME) -> int:
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


def _system_times() -> tuple[int, int, int] | None:
    if sys.platform != "win32":
        return None
    idle, kernel, user = _FILETIME(), _FILETIME(), _FILETIME()
    ok = ctypes.windll.kernel32.GetSystemTimes(
        ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
    )
    if not ok:
        return None
    return _filetime_value(idle), _filetime_value(kernel), _filetime_value(user)


def cpu_percent() -> float | None:
    """系统 CPU 瞬时占用（%）；首次调用只记录基准，返回 None。"""
    global _last_times
    now = _system_times()
    if now is None:
        return None
    prev = _last_times
    _last_times = now
    if prev is None:
        return None
    idle_d = now[0] - prev[0]
    kernel_d = now[1] - prev[1]
    user_d = now[2] - prev[2]
    total = kernel_d + user_d
    if total <= 0 or idle_d < 0:
        return None
    busy = total - idle_d
    return max(0.0, min(100.0, busy / total * 100.0))


def memory() -> tuple[float, float] | None:
    """(已用 GB, 总 GB)；失败返回 None。"""
    if sys.platform != "win32":
        return None
    stat = _MEMORYSTATUSEX()
    stat.dwLength = ctypes.sizeof(stat)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
        return None
    if not stat.ullTotalPhys:
        return None
    used = (stat.ullTotalPhys - stat.ullAvailPhys) / 1024**3
    return used, stat.ullTotalPhys / 1024**3


def process_info(pid: int) -> dict | None:
    """进程真实信息：运行时长（秒）与工作集内存（MB）；失败返回 None。"""
    if sys.platform != "win32" or pid <= 0:
        return None
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        created, exited, kernel, user = (_FILETIME() for _ in range(4))
        ok = ctypes.windll.kernel32.GetProcessTimes(
            handle,
            ctypes.byref(created),
            ctypes.byref(exited),
            ctypes.byref(kernel),
            ctypes.byref(user),
        )
        if not ok:
            return None
        # FILETIME: 1601-01-01 起的 100ns 计数，除以 10 得微秒
        started = datetime(1601, 1, 1) + timedelta(microseconds=_filetime_value(created) / 10)
        uptime = max(0.0, (datetime.utcnow() - started).total_seconds())

        counters = _PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(counters)
        mem_mb = None
        try:
            if ctypes.windll.psapi.GetProcessMemoryInfo(
                handle, ctypes.byref(counters), counters.cb
            ):
                mem_mb = counters.WorkingSetSize / 1024**2
        except (AttributeError, OSError):
            pass  # psapi 不可用时仍返回运行时长
        return {"pid": pid, "uptime": uptime, "memory_mb": mem_mb}
    except (OSError, AttributeError, ValueError, OverflowError):
        return None
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def human_uptime(seconds: float) -> str:
    """把秒数写成「3 天 4 小时」这类中文短句。"""
    total = int(seconds)
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    if days:
        return f"{days} 天 {hours} 小时"
    if hours:
        return f"{hours} 小时 {minutes} 分"
    return f"{minutes} 分" if minutes else "不足 1 分"
