"""PHP 多版本安装、切换、回退。"""

from __future__ import annotations

import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import requests

from core.downloader import download
from core.paths import load_config, resolve, save_config

# windows.php.net 的 VS16 / VS17 NTS x64 包名随版本变化，这里只记录主版本到发行通道的映射。
# 实际文件名在安装时从 releases 页解析，避免写死过期补丁号。
RELEASES_URL = "https://windows.php.net/downloads/releases/"
ARCHIVE_URL = "https://windows.php.net/downloads/releases/archives/"

_ZIP_RE = re.compile(r"href=\"(php-(\d+\.\d+\.\d+)-(?:nts|ts)-Win32-[^\"]*?-(?:x64|nts-x64)\.zip)\"")


class PHPManager:
    def __init__(self) -> None:
        cfg = load_config()
        php_cfg = cfg.get("php", {})
        self.versions_dir = resolve(php_cfg.get("versions_dir", "data/versions"))
        self.versions_dir.mkdir(parents=True, exist_ok=True)
        self.majors: list[str] = list(php_cfg.get("majors", ["8.4", "8.3", "8.0", "7.4"]))
        self._cache: dict[str, str] = {}

    def installed(self) -> list[str]:
        """已解压的版本目录名，例如 8.3.14。"""
        if not self.versions_dir.exists():
            return []
        names = []
        for p in self.versions_dir.iterdir():
            if p.is_dir() and (p / "php.exe").exists():
                names.append(p.name)
        return sorted(names, key=_version_key, reverse=True)

    def active(self) -> str:
        return str(load_config().get("php", {}).get("active", "") or "")

    def php_exe(self, version: str) -> Path | None:
        """version 可以是完整版本 8.3.14，或主版本 8.3（取该主版本最新已装）。"""
        exact = self.versions_dir / version / "php.exe"
        if exact.exists():
            return exact
        matches = [v for v in self.installed() if v == version or v.startswith(version + ".")]
        if not matches:
            return None
        matches.sort(key=_version_key, reverse=True)
        return self.versions_dir / matches[0] / "php.exe"

    def cgi_exe(self, version: str) -> Path | None:
        exe = self.php_exe(version)
        if exe is None:
            return None
        cgi = exe.parent / "php-cgi.exe"
        return cgi if cgi.exists() else None

    def ini_path(self, version: str) -> Path | None:
        exe = self.php_exe(version)
        if exe is None:
            return None
        ini = exe.parent / "php.ini"
        if ini.exists():
            return ini
        for name in ("php.ini-development", "php.ini-production"):
            src = exe.parent / name
            if src.exists():
                shutil.copy(src, ini)
                return ini
        return None

    def use(self, version: str) -> str:
        exe = self.php_exe(version)
        if exe is None:
            raise FileNotFoundError(f"未安装 PHP {version}")
        full = exe.parent.name
        cfg = load_config()
        cfg.setdefault("php", {})["active"] = full
        save_config(cfg)
        return full

    # ---------- 下载安装 ----------

    def available(self, refresh: bool = True) -> dict[str, str]:
        """{完整版本号: 下载地址}，只含 NTS x64 包。"""
        if not refresh and self._cache:
            return dict(self._cache)
        found: dict[str, str] = {}
        for base in (RELEASES_URL, ARCHIVE_URL):
            try:
                text = requests.get(base, timeout=30).text
            except requests.RequestException:
                continue
            for name, version in _ZIP_RE.findall(text):
                if "nts" not in name.lower():
                    continue
                found.setdefault(version, base + name)
        self._cache = found
        return dict(found)

    def latest_per_major(self) -> dict[str, str]:
        """{主版本: 该主版本最新完整版本}。"""
        result: dict[str, str] = {}
        for version in self.available():
            major = ".".join(version.split(".")[:2])
            if major not in result or _version_key(version) > _version_key(result[major]):
                result[major] = version
        return result

    def install(self, version: str, url: str | None = None, progress=None, cancel=None) -> str:
        """下载指定完整版本并解压到 versions_dir。progress 见 core.downloader.download。"""
        dest = self.versions_dir / version
        if dest.exists() and (dest / "php.exe").exists():
            return version
        if url is None:
            url = self.available().get(version)
        if not url:
            raise FileNotFoundError(f"找不到 PHP {version} 的 NTS x64 下载地址")
        zip_path = self.versions_dir / f"php-{version}.zip"
        download(url, zip_path, progress=progress, cancel=cancel)
        try:
            dest.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(zip_path) as zf:
                zf.extractall(dest)
        finally:
            zip_path.unlink(missing_ok=True)
        self.ini_path(version)
        return version

    def install_latest(self, major: str, progress=None, cancel=None) -> str:
        """下载该主版本最新 NTS x64 zip 并解压。返回完整版本号。"""
        versions = [v for v in self.available() if v.startswith(major + ".")]
        if not versions:
            raise FileNotFoundError(f"windows.php.net 上找不到 PHP {major} 的 NTS x64 包")
        version = max(versions, key=_version_key)
        return self.install(version, progress=progress, cancel=cancel)

    # ---------- 删除 ----------

    def stop_version_processes(self, version: str) -> list[int]:
        """结束从该版本目录启动的全部 php-cgi，返回被结束的 PID 列表。

        延迟导入：cgi_manager 顶层依赖 PHPManager，写在模块顶部会循环引用。
        进程枚举失败不应掩盖真正的删除错误，这里吞掉异常由 rmtree 自行报错。
        """
        from core.cgi_manager import terminate_version_processes

        try:
            return terminate_version_processes(self.versions_dir, version)
        except Exception:  # noqa: BLE001
            return []

    def remove(self, version: str) -> list[int]:
        """删除整个版本目录，返回被强制结束的 php-cgi PID 列表。

        Windows 上 php-cgi.exe 加载的 DLL 会被映像加载器锁住，直接 rmtree
        会抛 ``[WinError 5] 拒绝访问``（截图里的 brotlicommon.dll）。所以：
        先按版本目录终止所有 php-cgi（含 GUI 重启后的孤儿）→ 再删目录，
        只读文件由 onerror 兜底，句柄释放慢时重试一次。
        """
        dest = self.versions_dir / version
        stopped = self.stop_version_processes(version)
        if dest.exists():
            for attempt in range(2):
                try:
                    shutil.rmtree(dest, onerror=_force_remove)
                    break
                except OSError as exc:
                    if attempt:
                        raise OSError(
                            f"无法删除 PHP {version}：{exc}。\n"
                            "请确认该版本的 php-cgi / php.exe 已全部退出后重试；"
                            "目录可能只删除了一部分。"
                        ) from exc
                    # taskkill 是异步的，句柄偶尔还没释放；再清一次进程后重试
                    stopped += self.stop_version_processes(version)
                    time.sleep(0.3)
        cfg = load_config()
        php_cfg = cfg.setdefault("php", {})
        changed = False
        if php_cfg.get("active") == version:
            remaining = self.installed()  # 目录已删，自动回退到剩余最高版本
            php_cfg["active"] = remaining[0] if remaining else ""
            changed = True
        ports = php_cfg.get("cgi_ports")
        if isinstance(ports, dict) and version in ports:
            ports.pop(version)
            changed = True
        if changed:
            save_config(cfg)
        return list(dict.fromkeys(stopped))

    # ---------- fastcgi 端口 ----------

    def version_key(self, version: str) -> str:
        """版本号归一化：8.3 映射到已装的 8.3.x 目录名，未安装则原样返回。"""
        exe = self.php_exe(version)
        return exe.parent.name if exe else version

    def cgi_port(self, version: str) -> int:
        """给 PHP 版本分配一个固定的 fastcgi 端口。

        多版本共存时每个版本各占一个端口；分配结果记在 config.yaml 的
        php.cgi_ports 里，同一个版本永远拿到同一个端口。
        新分配时会自动避开 Windows TCP 排除端口段与已占用的端口。
        """
        key = self.version_key(version)
        if not key:
            raise ValueError("未指定 PHP 版本")
        cfg = load_config()
        php_cfg = cfg.setdefault("php", {})
        ports: dict[str, int] = php_cfg.setdefault("cgi_ports", {})
        if key in ports:
            return int(ports[key])
        used = {int(p) for p in ports.values()}
        port = find_free_cgi_port(_default_cgi_port(key), used=used)
        ports[key] = port
        save_config(cfg)
        return port

    def set_cgi_port(self, version: str, port: int) -> int:
        """手动指定某个 PHP 版本的 FastCGI 端口并写入 config.yaml。"""
        key = self.version_key(version)
        if not key:
            raise ValueError("未指定 PHP 版本")
        target = int(port)
        if not (1024 <= target <= 65535):
            raise ValueError("端口号必须在 1024–65535 之间")
        cfg = load_config()
        php_cfg = cfg.setdefault("php", {})
        ports: dict[str, int] = php_cfg.setdefault("cgi_ports", {})
        current = int(ports[key]) if key in ports else None
        if current == target:
            return target
        for other_ver, other_port in ports.items():
            if other_ver != key and int(other_port) == target:
                raise ValueError(f"端口 {target} 已被 PHP {other_ver} 使用")
        excluded = excluded_port_ranges(refresh=True)
        if is_port_excluded(target, excluded):
            raise ValueError(f"端口 {target} 位于 Windows 系统排除端口范围内，无法绑定")
        # netsh 的排除列表可能滞后（Hyper-V / WSL2 动态预留），最终以真实 bind 为准
        if not is_port_bindable(target):
            raise ValueError(
                f"端口 {target} 无法绑定：已被其它程序占用或系统保留；"
                "若已有本工具的 php-cgi 在监听，说明当前配置已是该端口，无需重复设置"
            )
        ports[key] = target
        save_config(cfg)
        return target

    def reassign_cgi_port(
        self,
        version: str,
        *,
        exclude_ports: set[int] | None = None,
    ) -> int:
        """为指定 PHP 版本重新分配一个可绑定的新端口（自动避开排除范围与冲突）。"""
        key = self.version_key(version)
        if not key:
            raise ValueError("未指定 PHP 版本")
        cfg = load_config()
        php_cfg = cfg.setdefault("php", {})
        ports: dict[str, int] = php_cfg.setdefault("cgi_ports", {})
        old_port = int(ports[key]) if key in ports else None
        used = {int(p) for v, p in ports.items() if v != key}
        if exclude_ports:
            used.update(int(p) for p in exclude_ports)
        if old_port is not None:
            used.add(old_port)
        preferred = _default_cgi_port(key)
        new_port = find_free_cgi_port(preferred, used=used)
        ports[key] = new_port
        save_config(cfg)
        return new_port


def _force_remove(func, path, exc_info) -> None:
    """shutil.rmtree 的 onerror：只读文件清掉只读位后重试一次。

    PHP 官方 zip 偶尔带 R 属性，Windows 上删这类文件同样报 WinError 5。
    """
    try:
        os.chmod(path, stat.S_IWRITE)
    except OSError:
        raise exc_info[1].with_traceback(exc_info[2])
    func(path)


# FastCGI 端口默认区间：避开 9000 段常见的 Windows / WSL2 / Docker 动态排除范围
CGI_PORT_MIN = 32100
CGI_PORT_MAX = 33000

_EXCLUDED_RANGE_RE = re.compile(r"^\s*(\d+)\s+(\d+)\s*\*?\s*$")
_EXCLUDED_TTL = 60.0
_EXCLUDED_CACHE: tuple[float, list[tuple[int, int]]] | None = None


def excluded_port_ranges(refresh: bool = False) -> list[tuple[int, int]]:
    """读取 Windows TCP 排除端口范围（Hyper-V / WSL2 / WinNAT 预留）。

    netsh 查询约需百毫秒且结果短期内稳定，缓存 60s；refresh=True 可强制重查。
    """
    global _EXCLUDED_CACHE
    if sys.platform != "win32":
        return []
    now = time.monotonic()
    if not refresh and _EXCLUDED_CACHE and now - _EXCLUDED_CACHE[0] < _EXCLUDED_TTL:
        return list(_EXCLUDED_CACHE[1])
    try:
        out = subprocess.run(
            ["netsh", "interface", "ipv4", "show", "excludedportrange", "protocol=tcp"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    ranges: list[tuple[int, int]] = []
    for line in (out.stdout or "").splitlines():
        m = _EXCLUDED_RANGE_RE.match(line)
        if m:
            start, end = int(m.group(1)), int(m.group(2))
            if start <= end:
                ranges.append((start, end))
    _EXCLUDED_CACHE = (now, ranges)
    return list(ranges)


def is_port_excluded(port: int, ranges: list[tuple[int, int]] | None = None) -> bool:
    """判断端口是否落在 Windows TCP 排除端口范围内。"""
    target = int(port)
    for start, end in excluded_port_ranges() if ranges is None else ranges:
        if start <= target <= end:
            return True
    return False


def is_port_bindable(port: int, host: str = "127.0.0.1") -> bool:
    """探测本地端口当前是否真的允许 bind（可识别占用与系统保留端口）。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, int(port)))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def find_free_cgi_port(
    preferred: int,
    *,
    used: set[int] | None = None,
    excluded: list[tuple[int, int]] | None = None,
) -> int:
    """从 preferred 开始寻找可用 FastCGI 端口（自动跳过已分配、系统排除及不可绑定端口）。

    搜索范围固定为 CGI_PORT_MIN–CGI_PORT_MAX，从首选端口往后扫到上界后折回下界。
    """
    taken = used or set()
    ranges = excluded_port_ranges() if excluded is None else excluded
    start = int(preferred)
    if not (CGI_PORT_MIN <= start <= CGI_PORT_MAX):
        start = CGI_PORT_MIN
    candidates = list(range(start, CGI_PORT_MAX + 1)) + list(range(CGI_PORT_MIN, start))
    for port in candidates:
        if port in taken:
            continue
        if is_port_excluded(port, ranges):
            continue
        if is_port_bindable(port):
            return port
    raise RuntimeError(f"php-cgi 可用端口已用尽（{CGI_PORT_MIN}–{CGI_PORT_MAX}）")


def _default_cgi_port(version: str) -> int:
    """首选端口：32100 + 主版本*100 + 次版本，例如 8.3.36 -> 32903、8.4.27 -> 32904。

    结果恒定落在 [32100, 33000) 内；主版本号异常大时对区间长度取模折回。
    """
    m = re.match(r"^(\d+)\.(\d+)", version.strip())
    if not m:
        return CGI_PORT_MIN
    offset = int(m.group(1)) * 100 + int(m.group(2))
    return CGI_PORT_MIN + offset % (CGI_PORT_MAX - CGI_PORT_MIN)


def _version_key(name: str) -> tuple:
    raw = name
    if raw.startswith("php-"):
        raw = raw.split("-")[1]
    parts = []
    for piece in raw.split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)
