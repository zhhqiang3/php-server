"""php-cgi 进程：每个 PHP 版本一个 fastcgi 后端，按端口管理，换版本先停旧进程。"""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

from core.php_manager import PHPManager
from core.site_manager import SiteManager, cgi_port_for

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
_DETACHED_FLAGS = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
_DEFAULT_FCGI_MAX_REQUESTS = "0"


def port_listening(port: int, host: str = "127.0.0.1", timeout: float = 0.25) -> bool:
    """探测指定本地 TCP 端口是否已接受连接。"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _tail_text(path: Path, max_bytes: int = 1024) -> str:
    """读取日志文件末尾一小段，用于启动失败时给出原因。"""
    try:
        if not path.exists():
            return ""
        data = path.read_bytes()
        if len(data) > max_bytes:
            data = data[-max_bytes:]
        return data.decode("utf-8", errors="replace").strip()
    except OSError:
        return ""


class CgiManager:
    """按监听端口管理 php-cgi：一个端口同时只允许一个进程。

    多版本 PHP 各占一个端口（端口由 PHPManager.cgi_port 统一分配），
    同版本的多个站点共用同一个 php-cgi 进程。
    站点改了 PHP 版本后再启动时，先把同端口旧版本进程停掉，再拉新版本，
    避免新旧进程抢占同一端口、请求仍打到旧版本。
    """

    def __init__(self) -> None:
        self.php = PHPManager()
        self.sites = SiteManager()
        # key 是监听端口，value 是 (版本目录名, Popen)
        self._procs: dict[int, tuple[str, subprocess.Popen]] = {}

    def log_path(self, version: str, port: int) -> Path:
        """php-cgi 的 stderr 日志路径（放在 data/logs 下，便于崩溃排查）。"""
        logs_dir = self.php.versions_dir.parent / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        safe_ver = re.sub(r"[^0-9A-Za-z._-]", "_", version)
        return logs_dir / f"php-cgi-{safe_ver}-{port}.log"

    def alive(self, port: int) -> bool:
        entry = self._procs.get(port)
        return entry is not None and entry[1].poll() is None

    def is_healthy(self, port: int) -> bool:
        """端口健康：本实例跟踪的进程存活，或端口正在真实监听。"""
        return self.alive(port) or port_listening(port)

    def start_site(self, site: dict) -> tuple[str, int]:
        version = site.get("php") or self.php.active()
        if not version:
            raise RuntimeError(f"站点 {site['name']} 没有指定 PHP 版本")
        cgi = self.php.cgi_exe(version)
        if cgi is None:
            raise FileNotFoundError(f"未找到 PHP {version} 的 php-cgi.exe")
        return cgi.parent.name, self.start(cgi.parent.name, cgi_port_for(site, self.php), cgi)

    def _wait_for_ready(
        self,
        proc: subprocess.Popen,
        version: str,
        port: int,
        log_file: Path | None,
        timeout: float = 2.0,
    ) -> None:
        """短轮询确认 php-cgi 未秒退且已开始监听目标端口。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            rc = proc.poll()
            if rc is not None:
                detail = _tail_text(log_file) if log_file is not None else ""
                hint = f"：{detail}" if detail else ""
                raise RuntimeError(f"php-cgi {version} (:{port}) 启动后立即退出（退出码 {rc}）{hint}")
            if port_listening(port, timeout=0.15):
                return
            time.sleep(0.05)
        rc = proc.poll()
        if rc is not None:
            detail = _tail_text(log_file) if log_file is not None else ""
            hint = f"：{detail}" if detail else ""
            raise RuntimeError(f"php-cgi {version} (:{port}) 启动后退出（退出码 {rc}）{hint}")
        # 仍在运行但端口尚未就绪时抛错，避免假启动
        raise RuntimeError(f"php-cgi {version} (:{port}) 启动超时：端口未在 {timeout:.1f}s 内监听")

    def start(
        self,
        version: str,
        port: int,
        exe: Path | None = None,
        *,
        verify: bool = True,
        timeout: float = 2.0,
    ) -> int:
        exe = exe or self.php.cgi_exe(version)
        if exe is None:
            raise FileNotFoundError(f"未找到 PHP {version} 的 php-cgi.exe")
        entry = self._procs.get(port)
        if entry is not None:
            if entry[1].poll() is None:
                if entry[0] == version:
                    return port  # 同版本同端口，直接复用
                self.stop(port)  # 换了版本：先停旧进程，避免它继续占着端口
            else:
                self._procs.pop(port, None)
        env = os.environ.copy()
        # Windows php-cgi 默认处理一定请求数（通常 500）后会自动退出，设为 0 禁用自退
        env.setdefault("PHP_FCGI_MAX_REQUESTS", _DEFAULT_FCGI_MAX_REQUESTS)
        log_file: Path | None = None
        stderr_target = subprocess.DEVNULL
        fh = None
        try:
            log_file = self.log_path(version, port)
            fh = log_file.open("ab")
            stderr_target = fh
        except OSError:
            fh = None
            stderr_target = subprocess.DEVNULL
        try:
            proc = subprocess.Popen(
                [str(exe), "-b", f"127.0.0.1:{port}"],
                cwd=str(exe.parent),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=stderr_target,
                creationflags=_DETACHED_FLAGS,
            )
        finally:
            if fh is not None:
                fh.close()
        if verify:
            self._wait_for_ready(proc, version, port, log_file, timeout=timeout)
        self._procs[port] = (version, proc)
        return port

    def stop(self, port: int) -> None:
        entry = self._procs.pop(port, None)
        if entry is None or entry[1].poll() is not None:
            return
        proc = entry[1]
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

    def stop_all(self) -> None:
        for port in list(self._procs):
            self.stop(port)

    def stop_version(self, version: str) -> list[int]:
        """停掉本实例跟踪的、属于该版本的所有 php-cgi，返回端口列表。

        只处理自己启动的进程；其它会话/旧实例遗留的孤儿由
        terminate_version_processes() 按版本目录兜底结束。
        """
        ports = [port for port, (ver, _) in self._procs.items() if ver == version]
        for port in ports:
            self.stop(port)
        return ports

    def sync_all(self) -> list[tuple[str, int]]:
        """按当前站点配置对齐 php-cgi 进程。

        需要的端口启动，站点改过 PHP 版本后旧端口上的进程会被停掉，
        多余的进程也会回收。返回 [(版本, 端口)]。
        """
        wanted: dict[int, tuple[str, Path]] = {}
        for site in self.sites.list_sites():
            version = site.get("php") or self.php.active()
            if not version:
                continue
            cgi = self.php.cgi_exe(version)
            if cgi is None:
                continue
            wanted[cgi_port_for(site, self.php)] = (cgi.parent.name, cgi)
        # 站点不再需要的端口：停掉
        for port in list(self._procs):
            if port not in wanted:
                self.stop(port)
        started: list[tuple[str, int]] = []
        for port, (version, cgi) in wanted.items():
            self.start(version, port, cgi)
            started.append((version, port))
        return started

    def restart_all(self) -> list[tuple[str, int]]:
        """全部停掉再按当前站点配置重新拉起（按端口去重），返回 [(版本, 端口)]。"""
        # 旧实例 / GUI 重启后遗留的孤儿进程不在这张表里，不先清掉就会
        # 在同一个端口上越堆越多（截图里 9804 有 3 个 php-cgi 就是这个原因）。
        self.cleanup_stale()
        self.stop_all()
        started: list[tuple[str, int]] = []
        seen_ports: set[int] = set()
        for site in self.sites.list_sites():
            port = cgi_port_for(site, self.php)
            if port in seen_ports:
                continue
            seen_ports.add(port)
            started.append(self.start_site(site))
        return started

    def cleanup_port(self, port: int) -> list[int]:
        """清理占用了指定端口的、属于本工具 versions_dir 的孤儿 php-cgi 进程。"""
        versions_root = str(self.php.versions_dir.resolve()).replace("/", "\\").lower().rstrip("\\") + "\\"
        tracked = {proc.pid for _, proc in self._procs.values() if proc.poll() is None}
        killed: list[int] = []
        for pid, cmdline in _list_php_cgi():
            if pid in tracked:
                continue
            parsed = _parse_php_cgi_cmdline(cmdline, versions_root)
            if parsed is None or parsed[1] != port:
                continue
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/F"],
                    capture_output=True,
                    timeout=10,
                    creationflags=CREATE_NO_WINDOW,
                )
                killed.append(pid)
            except (OSError, subprocess.TimeoutExpired):
                continue
        if killed:
            _wait_processes_gone(killed)
        return killed

    def running_ports(self) -> list[tuple[str, int]]:
        return [(v, p) for p, (v, proc) in self._procs.items() if proc.poll() is None]

    def discover_running_ports(self) -> list[tuple[str, int]]:
        """合并本实例跟踪的与系统中属于本工具 versions_dir 的 php-cgi 端口。

        GUI 与 MCP 各自是独立进程，各自内存里的 _procs 互不可见；
        状态查询时需从系统进程表补充发现由另一端拉起的 php-cgi。
        """
        ports: dict[int, str] = {
            port: ver for port, (ver, proc) in self._procs.items() if proc.poll() is None
        }
        versions_root = str(self.php.versions_dir.resolve()).replace("/", "\\").lower().rstrip("\\") + "\\"
        for _pid, cmdline in _list_php_cgi():
            parsed = _parse_php_cgi_cmdline(cmdline, versions_root)
            if parsed is None:
                continue
            version, port = parsed
            ports.setdefault(port, version)
        return sorted((ver, port) for port, ver in ports.items())

    def cleanup_stale(self) -> list[int]:
        """杀掉上次会话遗留的 php-cgi（exe 在本工具 versions_dir 下、未被当前跟踪）。

        GUI 重启后 _procs 丢失，之前拉起的进程就成了"孤儿"，会重复占端口、
        还可能停不掉。返回被杀掉的 pid 列表。
        """
        tracked = {proc.pid for _, proc in self._procs.values() if proc.poll() is None}
        versions_root = str(self.php.versions_dir.resolve()).lower()
        killed: list[int] = []
        for pid, cmdline in _list_php_cgi():
            if pid in tracked:
                continue
            if versions_root not in cmdline.lower():
                continue  # 不是本工具装的 PHP，不动它
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/F"],
                    capture_output=True,
                    timeout=10,
                    creationflags=CREATE_NO_WINDOW,
                )
                killed.append(pid)
            except (OSError, subprocess.TimeoutExpired):
                continue
        return killed


def version_processes(versions_dir: Path, version: str) -> list[tuple[int, str]]:
    """命令行里引用了该版本目录的 php-cgi 进程（含 GUI 重启后的孤儿）。

    命令行形如 ``D:\\...\\versions\\8.4.27\\php-cgi.exe -b 127.0.0.1:9804``，
    用「版本目录 + 分隔符」匹配，避免 8.4.27 误伤 8.4.278。
    """
    target = str((versions_dir / version).resolve()).replace("/", "\\").lower()
    marker = target.rstrip("\\") + "\\"
    result = []
    for pid, cmdline in _list_php_cgi():
        cmd = (cmdline or "").replace("/", "\\").lower()
        if marker in cmd or cmd.rstrip('" ').endswith(target):
            result.append((pid, cmdline))
    return result


_BIND_PORT_RE = re.compile(r"(?:^|\s)-b\s+\"?[^\s\"]*:(\d+)\"?")


def _parse_php_cgi_cmdline(cmdline: str, versions_root: str) -> tuple[str, int] | None:
    """从 php-cgi 命令行解析 (版本号, 监听端口)；不属于 versions_root 返回 None。"""
    norm = (cmdline or "").replace("/", "\\")
    idx = norm.lower().find(versions_root)
    if idx < 0:
        return None
    rest = norm[idx + len(versions_root):]
    version, sep, _ = rest.partition("\\")
    if not sep or not version:
        return None
    m = _BIND_PORT_RE.search(norm)
    if not m:
        return None
    return version, int(m.group(1))


def terminate_version_processes(versions_dir: Path, version: str) -> list[int]:
    """强制结束从该版本目录启动的所有 php-cgi，返回被结束的 PID。

    Windows 的映像加载器会锁住已加载的 DLL，直接 rmtree 会抛
    ``[WinError 5] 拒绝访问``；删除 PHP 版本前必须先释放这些句柄。
    用 taskkill /F 而非 Popen.terminate，是因为要覆盖本实例未跟踪的
    孤儿进程（GUI 重启后 _procs 会丢）。
    """
    if sys.platform != "win32":
        return []
    targets = version_processes(versions_dir, version)
    if not targets:
        return []
    for pid, _ in targets:
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/F"],
                capture_output=True,
                timeout=10,
                creationflags=CREATE_NO_WINDOW,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    _wait_processes_gone([pid for pid, _ in targets])
    return [pid for pid, _ in targets]


def _wait_processes_gone(pids: list[int], timeout_ms: int = 4000) -> None:
    """等进程对象真正退出（DLL 句柄释放）再返回，避免 taskkill 异步导致删除抢跑。"""
    if sys.platform != "win32" or not pids:
        return
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.WaitForSingleObject.restype = wintypes.DWORD
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL
    # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
    desired = 0x00100000 | 0x1000
    handles = [h for h in (k32.OpenProcess(desired, False, pid) for pid in pids) if h]
    for handle in handles:
        k32.WaitForSingleObject(handle, timeout_ms)
        k32.CloseHandle(handle)


def _list_php_cgi() -> list[tuple[int, str]]:
    """枚举系统里的 php-cgi.exe，返回 (pid, 命令行)。查询失败返回空。

    注意先强制 PS 输出编码为 UTF-8：PowerShell 5.1 在中文系统默认输出 GBK，
    按管道解码会把含中文路径的命令行解成乱码，导致按 versions_dir 匹配失败、
    发现不了任何 php-cgi 进程。
    """
    try:
        out = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
                "Get-CimInstance Win32_Process -Filter \"Name='php-cgi.exe'\" "
                "| ForEach-Object { \"$($_.ProcessId)|$($_.CommandLine)\" }",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    result: list[tuple[int, str]] = []
    for line in out.stdout.splitlines():
        pid, sep, cmdline = line.partition("|")
        if sep and pid.strip().isdigit():
            result.append((int(pid), cmdline))
    return result
