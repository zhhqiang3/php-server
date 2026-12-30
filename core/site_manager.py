"""站点：每个站点的元数据与独立 nginx 配置片段。"""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path

from core.paths import load_config, resolve
from core.php_manager import PHPManager, _default_cgi_port

_SERVER_RE = re.compile(r"^\s*server\s*\{", re.MULTILINE)
_SERVER_NAME_RE = re.compile(r"^\s*server_name\s+([^;]+);", re.MULTILINE | re.IGNORECASE)
_FASTCGI_PORT_RE = re.compile(r"(\bfastcgi_pass\s+[^\s;]*:)(\d+)(\s*;)", re.IGNORECASE)

# 站点时间戳统一用本地时间字符串：字段定长、可直接按字符串排序，也方便界面展示
STAMP_FMT = "%Y-%m-%d %H:%M:%S"


def now_stamp() -> str:
    """当前本地时间戳（YYYY-MM-DD HH:MM:SS）。"""
    return datetime.now().strftime(STAMP_FMT)


def _file_stamp(path: Path) -> str:
    """老站点没有 created_at 时，用 site.json 的修改时间兜底。"""
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).strftime(STAMP_FMT)
    except OSError:
        return ""


class SiteManager:
    def __init__(self) -> None:
        cfg = load_config()
        nginx = cfg.get("nginx", {})
        self.sites_dir = resolve(nginx.get("sites_dir", "data/sites"))
        self.nginx_dir = resolve(nginx.get("dir", "data/nginx"))
        self.default_port = int(nginx.get("default_port", 8080))
        self.sites_dir.mkdir(parents=True, exist_ok=True)
        self.php = PHPManager()

    # ---------- 读取 ----------

    def list_sites(self) -> list[dict]:
        sites = []
        if not self.sites_dir.exists():
            return sites
        for p in sorted(self.sites_dir.iterdir()):
            meta = p / "site.json"
            if meta.exists():
                try:
                    site = json.loads(meta.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if not site.get("created_at"):
                    # 兼容旧版 site.json：按元数据文件时间补一个创建时间（下次保存元数据时落盘）
                    site["created_at"] = _file_stamp(meta)
                sites.append(site)
        return sites

    def touch(self, name: str, when: str | None = None) -> dict | None:
        """记录站点最近一次被使用的时间；站点不存在返回 None。"""
        site = self.get(name)
        if site is None:
            return None
        site["last_used_at"] = when or now_stamp()
        self._save_meta(name, site)
        return site

    def recent_sites(self, limit: int | None = None) -> list[dict]:
        """按「最近使用」排序的站点：用过的按 last_used_at，没用过的按创建时间。
        同一时间按名称稳定排序；limit 为 None 返回全部。
        """
        sites = sorted(self.list_sites(), key=lambda s: str(s.get("name", "")))
        sites.sort(
            key=lambda s: str(s.get("last_used_at") or s.get("created_at") or ""),
            reverse=True,
        )
        return sites[:limit] if limit is not None else sites

    def get(self, name: str) -> dict | None:
        return next((s for s in self.list_sites() if s["name"] == name), None)

    def conf_path(self, name: str) -> Path:
        return self.sites_dir / name / "site.conf"

    def read_conf(self, name: str) -> str:
        path = self.conf_path(name)
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8", errors="replace")

    def write_conf(self, name: str, text: str) -> Path:
        path = self.conf_path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8", newline="") as f:
            f.write(text)
        return path

    # ---------- 增删改 ----------

    def add(self, name: str, host: str, port: int, root: str, php_version: str) -> dict:
        name = self._check_name(name)
        folder = self.sites_dir / name
        if folder.exists():
            raise FileExistsError(f"站点 {name} 已存在")
        self._check_conflict(port, host, exclude=name)
        root_path = Path(root).expanduser()
        root_path.mkdir(parents=True, exist_ok=True)
        index = root_path / "index.php"
        if not index.exists():
            index.write_text("<?php phpinfo(); ?>\n", encoding="utf-8")
        site = {
            "name": name,
            "host": host.strip() or "127.0.0.1",
            "port": int(port),
            "root": str(root_path),
            "php": php_version,
            "created_at": now_stamp(),
        }
        folder.mkdir(parents=True, exist_ok=True)
        self._save_meta(name, site)
        self.write_conf(name, self.server_block(site))
        self.write_nginx_conf()
        return site

    def update(
        self,
        name: str,
        host: str | None = None,
        port: int | None = None,
        root: str | None = None,
        php_version: str | None = None,
        regenerate: bool = False,
    ) -> dict:
        site = self.get(name)
        if site is None:
            raise FileNotFoundError(f"站点 {name} 不存在")
        new_host = host.strip() if host is not None else site["host"]
        new_port = int(port) if port is not None else int(site["port"])
        # 只在「同端口 + 同域名」时冲突；换了域名或换了端口都能共存
        self._check_conflict(new_port, new_host, exclude=name)
        site["host"] = new_host or "127.0.0.1"
        site["port"] = new_port
        if root is not None:
            site["root"] = str(Path(root).expanduser())
        if php_version is not None:
            site["php"] = php_version
        self._save_meta(name, site)
        if regenerate:
            self.write_conf(name, self.server_block(site))
        self.write_nginx_conf()
        return site

    def remove(self, name: str) -> None:
        folder = self.sites_dir / name
        if folder.exists():
            shutil.rmtree(folder)
        self.write_nginx_conf()

    def _save_meta(self, name: str, site: dict) -> None:
        (self.sites_dir / name / "site.json").write_text(
            json.dumps(site, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def rebind_fastcgi_port(
        self,
        old_port: int,
        new_port: int,
        version: str | None = None,
        names: list[str] | None = None,
    ) -> list[str]:
        """把 fastcgi 端口由 old_port 改到 new_port，同步 site.json 与 site.conf。

        只替换 fastcgi_pass 那一行里恰好等于 old_port 的端口，用户手改过的其它
        片段内容保持不动；version 给定时只改绑定在该版本上的站点。
        names 是换端口前算好的绑定站点列表（config.yaml 已改后不能再按端口反查）。
        返回实际改动的站点名列表，供换端口流程做失败回滚与结果提示。
        """
        old, new = int(old_port), int(new_port)
        if old == new:
            return []
        key = self.php.version_key(version) if version else None
        allowed = set(names) if names is not None else None
        changed: list[str] = []
        for site in self.list_sites():
            name = site["name"]
            if allowed is not None and name not in allowed:
                continue
            if key and self.php.version_key(site.get("php") or self.php.active() or "") != key:
                continue
            if allowed is None and cgi_port_for(site, self.php) != old:
                continue
            touched = False
            if int(site.get("cgi_port") or 0) == old:
                site["cgi_port"] = new
                self._save_meta(name, site)
                touched = True
            conf = self.conf_path(name)
            if conf.exists():
                text = conf.read_text(encoding="utf-8", errors="replace")

                def _replace(m, target=new):
                    return f"{m.group(1)}{target}{m.group(3)}" if int(m.group(2)) == old else m.group(0)

                replaced, n = _FASTCGI_PORT_RE.subn(_replace, text)
                if n and any(int(m.group(2)) == old for m in _FASTCGI_PORT_RE.finditer(text)):
                    with conf.open("w", encoding="utf-8", newline="") as f:
                        f.write(replaced)
                    touched = True
            if touched:
                changed.append(name)
        return changed


    @staticmethod
    def _check_name(name: str) -> str:
        name = name.strip()
        if not name or any(c in name for c in r'\/:*?"<>|'):
            raise ValueError("站点名不合法")
        return name

    def _check_conflict(self, port: int, host: str, exclude: str | None = None) -> None:
        """只有「同端口 + 同域名」才算冲突。

        nginx 按 Host 请求头分发虚拟主机，所以同一端口上可以有多个不同域名的
        站点；只有域名也一样时后一个 server 块会被 nginx 忽略。
        """
        want = (host or "").strip().lower()
        for s in self.list_sites():
            if s.get("name") == exclude:
                continue
            if int(s.get("port", 0)) != int(port):
                continue
            other = str(s.get("host", "")).strip().lower()
            if other == want:
                raise ValueError(f"端口 {port} 上的域名 {host} 已被站点 {s['name']} 使用")

    # ---------- 配置生成 ----------

    def server_block(self, site: dict) -> str:
        root = Path(site["root"]).as_posix()
        host = site["host"]
        port = site["port"]
        php = site.get("php") or self.php.active() or "php"
        cgi_port = cgi_port_for(site, self.php)
        return f"""server {{
    listen {port};
    server_name {host};
    root {root};
    index index.php index.html;

    location / {{
        try_files $uri $uri/ /index.php?$query_string;
    }}

    location ~ \\.php$ {{
        fastcgi_pass 127.0.0.1:{cgi_port};
        fastcgi_index index.php;
        fastcgi_param SCRIPT_FILENAME $document_root$fastcgi_script_name;
        include fastcgi_params;
        # php version: {php}
    }}
}}
"""

    def write_nginx_conf(self) -> Path:
        """主配置只包含各站点自己的 site.conf，手工改过的片段不会被覆盖。"""
        conf_dir = self.nginx_dir / "conf"
        conf_dir.mkdir(parents=True, exist_ok=True)
        includes = "\n".join(
            f"    include {self.conf_path(s['name']).as_posix()};"
            for s in self.list_sites()
            if self.conf_path(s["name"]).exists()
        )
        text = f"""worker_processes 1;
error_log logs/error.log;
pid logs/nginx.pid;

events {{
    worker_connections 256;
}}

http {{
    include mime.types;
    default_type application/octet-stream;
    sendfile on;
    access_log logs/access.log;
{self._server_names_hash_block()}
{includes}
}}
"""
        path = conf_dir / "nginx.conf"
        with path.open("w", encoding="utf-8", newline="") as f:
            f.write(text)
        (self.nginx_dir / "logs").mkdir(parents=True, exist_ok=True)
        return path

    def _longest_server_name(self) -> int:
        """站点里最长的 server_name 字节数：site.json 的 host 加上 site.conf 里手写的别名。

        别名可能比 host 长（如 xtx-fenzhan 的 host 是 23 字节的 ua.fenzhan...，
        site.conf 里另有 29 字节的 qianxihe.fenzhan...），只扫 host 会算小桶大小。
        """
        longest = 0
        for s in self.list_sites():
            for n in str(s.get("host") or "").split():
                longest = max(longest, len(n))
            conf = self.conf_path(s["name"])
            if not conf.exists():
                continue
            try:
                text = conf.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for m in _SERVER_NAME_RE.finditer(text):
                for n in m.group(1).split():
                    longest = max(longest, len(n))
        return longest

    def _server_names_hash_block(self) -> str:
        """域名越长/越多，nginx 默认 32 字节的 server_names_hash 会建不起来。

        实测 nginx 1.31 在 31 字节的域名上就报 "should increase
        server_names_hash_bucket_size: 32"，所以只要域名超过 16 字节就按最长域名
        推一个够用的桶大小（2 的幂，最小 64）；短域名保持默认，不加多余设置。
        """
        longest = self._longest_server_name()
        if longest <= 16:
            return ""
        size = 64
        while size <= longest:
            size *= 2
        return f"\n    server_names_hash_bucket_size {size};"

    def next_port(self) -> int:
        used = {int(s["port"]) for s in self.list_sites()}
        port = self.default_port
        while port in used:
            port += 1
        return port

    def next_free_port(self, preferred: int = 80, host: str = "") -> int:
        """给站点建议端口：优先 preferred，只有同端口同域名被占用才往后找。

        同一端口上放不同域名的站点是合法的（nginx 按 Host 头分发虚拟主机），
        所以端口被别的域名占了并不算冲突。
        """
        want = (host or "").strip().lower()
        used = {
            int(s["port"])
            for s in self.list_sites()
            if str(s.get("host", "")).strip().lower() == want
        }
        port = int(preferred)
        while port in used:
            port += 1
        return port


def cgi_port_for_version(version: str, php: PHPManager | None = None) -> int:
    """PHP 版本对应的 fastcgi 端口。

    优先用 PHPManager 里登记的固定端口（多版本各占一个），登记失败时退回
    按版本号推算的端口。
    """
    php = php or PHPManager()
    try:
        return php.cgi_port(version)
    except Exception:  # noqa: BLE001 — 端口分配失败时用推算值兜底
        return _default_cgi_port(version)


def cgi_port_for(site: dict, php: PHPManager | None = None) -> int:
    """站点的 php-cgi 端口：site.json 里显式记了 cgi_port 就用它，否则按 PHP 版本取。"""
    if site.get("cgi_port"):
        return int(site["cgi_port"])
    version = site.get("php") or (php or PHPManager()).active() or "8.0"
    return cgi_port_for_version(version, php)
