"""Nginx 进程与安装：查找 nginx.exe、启动、停止、重载、从官网下载安装。"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path

import requests

from core.downloader import download
from core.paths import load_config, resolve, save_config
from core.site_manager import SiteManager

DOWNLOAD_PAGE = "https://nginx.org/en/download.html"
_VERSION_RE = re.compile(r'href="/download/nginx-(\d+\.\d+\.\d+)\.zip"')


class NginxManager:
    def __init__(self) -> None:
        self.sites = SiteManager()
        self.prefix = self.sites.nginx_dir
        self._cache: list[tuple[str, str]] = []

    def exe(self) -> Path | None:
        local = self.prefix / "nginx.exe"
        if local.exists():
            return local
        found = shutil.which("nginx")
        return Path(found) if found else None

    def installed(self) -> bool:
        return (self.prefix / "nginx.exe").exists()

    def version(self) -> str | None:
        """已安装 nginx 的版本号，未安装返回 None。"""
        exe = self.exe()
        if exe is None or exe.parent != self.prefix:
            return None
        try:
            out = subprocess.run(
                [str(exe), "-v"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                cwd=str(self.prefix),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            return None
        m = re.search(r"nginx/(\d+\.\d+\.\d+)", (out.stderr or "") + (out.stdout or ""))
        return m.group(1) if m else None

    def available(self, refresh: bool = True) -> list[tuple[str, str]]:
        """官网 Windows 版列表 [(版本, 下载地址)]，新版本在前。"""
        cached = getattr(self, "_cache", None)
        if not refresh and cached:
            return list(cached)
        text = requests.get(DOWNLOAD_PAGE, timeout=30).text
        seen: dict[str, str] = {}
        for version in _VERSION_RE.findall(text):
            seen.setdefault(version, f"https://nginx.org/download/nginx-{version}.zip")
        result = sorted(seen.items(), key=lambda kv: _key(kv[0]), reverse=True)
        self._cache = result
        return list(result)

    def latest_stable(self) -> tuple[str, str] | None:
        """官网当前标注的 Stable version（找不到时退回列表最新版本）。"""
        text = requests.get(DOWNLOAD_PAGE, timeout=30).text
        m_sec = re.search(r"Stable\s+version(.*?)(?:<h4|Legacy\s+versions|$)", text, re.IGNORECASE | re.DOTALL)
        if m_sec:
            m_ver = _VERSION_RE.search(m_sec.group(1))
            if m_ver:
                v = m_ver.group(1)
                return v, f"https://nginx.org/download/nginx-{v}.zip"
        seen = sorted(
            set(_VERSION_RE.findall(text)),
            key=_key,
            reverse=True,
        )
        if not seen:
            return None
        v = seen[0]
        return v, f"https://nginx.org/download/nginx-{v}.zip"

    def install(self, version: str, url: str | None = None, progress=None, cancel=None) -> str:
        """下载官网 Windows 包并解压到 data/nginx（覆盖旧版本文件）。"""
        if self.running():
            raise RuntimeError("请先停止 Nginx 再安装")
        if url is None:
            url = f"https://nginx.org/download/nginx-{version}.zip"
        self.prefix.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="php-server-nginx-") as tmp:
            zip_path = Path(tmp) / f"nginx-{version}.zip"
            download(url, zip_path, progress=progress, cancel=cancel)
            with zipfile.ZipFile(zip_path) as zf:
                # 官方包内是一层 nginx-X.Y.Z/ 目录，去掉它
                top = f"nginx-{version}/"
                for member in zf.infolist():
                    name = member.filename.replace("\\", "/")
                    if not name.startswith(top):
                        continue
                    rel = name[len(top):]
                    if not rel:
                        continue
                    target = self.prefix / rel
                    if name.endswith("/"):
                        target.mkdir(parents=True, exist_ok=True)
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(member) as src, target.open("wb") as dst:
                        shutil.copyfileobj(src, dst)
        cfg = load_config()
        cfg.setdefault("nginx", {})["version"] = version
        save_config(cfg)
        self.sites.write_nginx_conf()
        return version

    # ---------- 进程 ----------

    def running(self) -> bool:
        pid = self.prefix / "logs" / "nginx.pid"
        if not pid.exists():
            return False
        try:
            n = int(pid.read_text(encoding="utf-8", errors="replace").strip())
        except (ValueError, OSError):
            return False
        try:
            out = subprocess.run(
                ["tasklist", "/FI", f"PID eq {n}", "/FI", "IMAGENAME eq nginx.exe", "/NH"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        stdout = out.stdout or ""
        return "nginx.exe" in stdout.lower() and bool(re.search(rf"\b{n}\b", stdout))

    def start(self) -> None:
        exe = self.exe()
        if exe is None:
            raise FileNotFoundError(
                "未找到 nginx.exe。请在「Nginx」页从官网下载安装。"
            )
        if self.running():
            return
        self.sites.write_nginx_conf()
        # nginx 在 Windows 上主进程常驻前台，绝不能 subprocess.run 等它退出（会卡死 UI）。
        # 加上 CREATE_NEW_PROCESS_GROUP，防止 MCP 宿主客户端退出时误杀服务进程。
        # stdout/stderr 写入日志文件而非 PIPE，避免常驻后输出超过 4KB 引发管道死锁。
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        logs_dir = self.prefix / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        startup_log = logs_dir / "nginx_startup.log"
        log_pos = startup_log.stat().st_size if startup_log.exists() else 0
        fh = None
        out_target = subprocess.DEVNULL
        try:
            fh = startup_log.open("ab")
            out_target = fh
        except OSError:
            fh = None
            out_target = subprocess.DEVNULL
        try:
            proc = subprocess.Popen(
                [str(exe), "-p", str(self.prefix), "-c", "conf/nginx.conf"],
                cwd=str(self.prefix),
                stdin=subprocess.DEVNULL,
                stdout=out_target,
                stderr=subprocess.STDOUT if fh is not None else subprocess.DEVNULL,
                creationflags=flags,
            )
        finally:
            if fh is not None:
                fh.close()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                text = _read_log_since(startup_log, log_pos)
                raise RuntimeError(text or f"nginx 立即退出，退出码 {proc.returncode}")
            if self.running():
                return
            time.sleep(0.1)
        raise RuntimeError("nginx 启动超时：进程仍在运行但未写出 logs/nginx.pid，请查看 logs/error.log")

    def stop(self, timeout: float = 3.0) -> None:
        exe = self.exe()
        if exe is None or not self.running():
            return
        pid_file = self.prefix / "logs" / "nginx.pid"
        pid: int | None = None
        try:
            pid = int(pid_file.read_text(encoding="utf-8", errors="replace").strip())
        except (ValueError, OSError):
            pid = None
        result = self._run([str(exe), "-p", str(self.prefix), "-s", "stop"], check=False)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.running():
                return
            time.sleep(0.1)
        # 优雅停止超时时兜底强杀并清理陈旧 pid 文件，避免快速重启时端口未释放
        if pid is not None:
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/F", "/T"],
                    capture_output=True,
                    timeout=10,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
            time.sleep(0.1)
        if not self.running():
            try:
                pid_file.unlink(missing_ok=True)
            except OSError:
                pass
            return
        if result.returncode != 0:
            raise RuntimeError(_nginx_error(result))
        raise RuntimeError("nginx 停止超时，进程仍在运行")

    def uninstall(self, keep_sites: bool = True) -> None:
        """卸载 Nginx：删除程序目录。运行中会先停止。

        keep_sites=True 时保留各站点的 site.conf/site.json（它们存在
        data/sites/ 下，本来就不在 nginx 目录里），重装后自动恢复。
        """
        if self.running():
            self.stop()
        if self.prefix.exists():
            shutil.rmtree(self.prefix)
        cfg = load_config()
        if "version" in cfg.get("nginx", {}):
            del cfg["nginx"]["version"]
            save_config(cfg)

    def reload(self) -> None:
        exe = self.exe()
        if exe is None:
            raise FileNotFoundError("未找到 nginx.exe")
        conf_path = self.prefix / "conf" / "nginx.conf"
        backup: bytes | None = None
        if conf_path.exists():
            try:
                backup = conf_path.read_bytes()
            except OSError:
                backup = None

        def _restore_backup() -> None:
            if backup is not None:
                try:
                    conf_path.write_bytes(backup)
                except OSError:
                    pass

        self.sites.write_nginx_conf()
        # 先做 nginx -t 校验，失败则回滚旧配置，避免损坏线上配置
        check = self._run([str(exe), "-p", str(self.prefix), "-t"], check=False)
        if check.returncode != 0:
            _restore_backup()
            raise RuntimeError(f"nginx 配置校验失败（已回滚）：{_nginx_error(check)}")
        if self.running():
            result = self._run([str(exe), "-p", str(self.prefix), "-s", "reload"], check=False)
            if result.returncode != 0:
                _restore_backup()
                raise RuntimeError(_nginx_error(result))
        else:
            try:
                self.start()
            except Exception:
                _restore_backup()
                raise

    def test_config(self) -> str:
        exe = self.exe()
        if exe is None:
            raise FileNotFoundError("未找到 nginx.exe")
        self.sites.write_nginx_conf()
        result = self._run([str(exe), "-p", str(self.prefix), "-t"], check=False)
        if result.returncode != 0:
            raise RuntimeError(_nginx_error(result))
        return (result.stderr or result.stdout or "").strip()

    def _run(self, args: list[str], check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(
            args,
            cwd=str(self.prefix),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )


def _read_log_since(path: Path, offset: int) -> str:
    """读取日志文件中 offset 之后的新增内容（启动失败时提取报错）。"""
    try:
        if not path.exists():
            return ""
        with path.open("rb") as f:
            f.seek(max(0, offset))
            return f.read(4096).decode("utf-8", errors="replace").strip()
    except OSError:
        return ""


def _nginx_error(result: subprocess.CompletedProcess) -> str:
    text = ((result.stderr or "") + (result.stdout or "")).strip()
    return text or f"nginx 退出码 {result.returncode}"


def _key(version: str) -> tuple:
    return tuple(int(p) for p in version.split("."))


def nginx_dir() -> Path:
    return resolve((load_config().get("nginx") or {}).get("dir", "data/nginx"))
