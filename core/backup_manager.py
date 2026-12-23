"""配置导出与导入：打包配置、自动下载缺失的 PHP / Nginx 版本并还原站点。"""

from __future__ import annotations

import json
import re
import shutil
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Callable

import yaml

from core import events, paths, version_pruner as vp
from core.hosts_manager import HostsManager
from core.nginx_manager import NginxManager
from core.php_manager import CGI_PORT_MIN, PHPManager, _version_key
from core.site_manager import SiteManager, cgi_port_for_version

SCHEMA_VERSION = 1
_ROOT_RE = re.compile(r"^(\s*root\s+)([^;]+)(;\s*)$", re.MULTILINE)
_PHP_COMMENT_RE = re.compile(r"(#\s*php version:\s*).*$", re.MULTILINE)


def _rewrite_prefix(value: str, old_prefix: str, new_prefix: Path) -> str:
    """把导出环境里的旧前缀路径改写成当前机器的新前缀（兼容正反斜杠）。"""
    if not old_prefix:
        return value
    old_p = Path(old_prefix)
    for old, new in (
        (str(old_p), str(new_prefix)),
        (old_p.as_posix(), new_prefix.as_posix()),
    ):
        value = re.sub(re.escape(old), lambda _m, n=new: n, value, flags=re.IGNORECASE)
    return value


def _resolve_site_root(site: dict, old_root: str) -> str:
    """把导出包里的站点 root 映射到当前环境。"""
    rel = str(site.get("root_rel") or "").strip().replace("\\", "/")
    if rel and not rel.startswith("/") and ".." not in Path(rel).parts:
        return str((paths.ROOT / rel).resolve())
    raw = str(site.get("root") or "").strip()
    if raw and old_root:
        remapped = _rewrite_prefix(raw, old_root, paths.ROOT)
        if remapped != raw:
            return str(Path(remapped))
    return raw or str((paths.ROOT / "data" / "www").resolve())


def _pick_php_target(wanted: str, available: dict[str, str]) -> str:
    """按「精确匹配 -> 同主版本最新 -> 全局最新稳定版」解析可下载的 PHP 版本。"""
    if not available:
        raise RuntimeError("无法获取 PHP 可下载版本列表，请检查网络连接")
    if wanted in available:
        return wanted
    parts = wanted.split(".")
    if len(parts) >= 2:
        major = f"{parts[0]}.{parts[1]}"
        same_major = [v for v in available if v.startswith(major + ".")]
        if same_major:
            return max(same_major, key=_version_key)
    return max(available, key=_version_key)


def _apply_php_profile(
    ini_path: Path,
    exported_text: str,
    old_php_dir: str,
    old_root: str,
    new_dir: Path,
) -> list[str]:
    """把导出的 php.ini 用户设置与扩展安全合并到目标版本 php.ini（写前自动备份）。"""
    new_text = ini_path.read_text(encoding="utf-8", errors="replace")
    new_settings = vp._settings(new_text)

    custom: dict[str, str] = {}
    for key, value in vp._settings(exported_text).items():
        if key == "extension_dir":
            continue
        rewritten = _rewrite_prefix(value, old_php_dir, new_dir)
        rewritten = _rewrite_prefix(rewritten, old_root, paths.ROOT)
        if new_settings.get(key) != rewritten:
            custom[key] = rewritten

    merged_exts = vp._enabled_extensions(exported_text) | vp._enabled_extensions(new_text)
    kept, skipped = vp._filter_extensions(new_dir, new_dir, merged_exts, dry_run=False)
    lines = vp._apply_directives(vp._apply_extensions(new_text.splitlines(), kept), custom)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = ini_path.parent / f"php.ini.before-import-{stamp}"
    shutil.copy2(ini_path, backup)
    with ini_path.open("w", encoding="utf-8", newline="") as f:
        f.write("\n".join(lines) + "\n")
    return skipped


def _patch_site_conf(conf_text: str, root: str, cgi_port: int, php_version: str) -> str:
    """更新站点 site.conf 的 root 与 fastcgi 端口，保留用户手写的其它配置。"""
    root_posix = Path(root).as_posix()
    text = _ROOT_RE.sub(lambda m: f"{m.group(1)}{root_posix}{m.group(3)}", conf_text)
    text = vp._FASTCGI_RE.sub(lambda m: f"{m.group(1)}{cgi_port}{m.group(2)}", text)
    text = _PHP_COMMENT_RE.sub(lambda m: f"{m.group(1)}{php_version}", text)
    return text


def export_backup(zip_path: str | Path) -> dict:
    """将当前配置（config、php.ini、站点配置、hosts）打包导出为 zip（不含二进制和网站目录）。"""
    out = Path(zip_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    cfg = paths.load_config()
    php = PHPManager()
    nginx = NginxManager()
    sites = SiteManager()
    hosts = HostsManager()

    site_list = sites.list_sites()
    installed_php = php.installed()
    nginx_installed = nginx.installed()
    nginx_ver = (nginx.version() if nginx_installed else None) or str(
        (cfg.get("nginx") or {}).get("version") or ""
    )

    root_resolved = paths.ROOT.resolve()
    ports_cfg = (cfg.get("php") or {}).get("cgi_ports") or {}
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "paths": {
            "root": str(paths.ROOT),
            "php_versions_dir": str(php.versions_dir),
        },
        "nginx": {
            "installed": nginx_installed,
            "version": nginx_ver,
        },
        "php": {
            "active": php.active(),
            "versions": installed_php,
            "cgi_ports": {str(k): int(v) for k, v in ports_cfg.items()},
        },
        "sites": [s["name"] for s in site_list],
    }

    hosts_entries = [[ip, host] for ip, host in hosts.entries()]

    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        zf.writestr(
            "config.yaml",
            yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False),
        )
        zf.writestr("hosts.json", json.dumps(hosts_entries, ensure_ascii=False, indent=2))

        for ver in installed_php:
            ini = php.versions_dir / ver / "php.ini"
            if ini.exists():
                zf.write(ini, f"php_profiles/{ver}/php.ini")

        for site in site_list:
            name = site["name"]
            payload = dict(site)
            raw_root = str(site.get("root") or "").strip()
            if raw_root:
                try:
                    rel = Path(raw_root).resolve().relative_to(root_resolved)
                    payload["root_rel"] = rel.as_posix()
                except ValueError:
                    pass
            zf.writestr(
                f"sites/{name}/site.json",
                json.dumps(payload, ensure_ascii=False, indent=2),
            )
            conf = sites.conf_path(name)
            if conf.exists():
                zf.write(conf, f"sites/{name}/site.conf")

    events.publish("SUCCESS", "backup", f"已导出配置包：{out.name}")
    return {
        "path": str(out),
        "php_versions": installed_php,
        "nginx_version": nginx_ver if nginx_installed else None,
        "sites": [s["name"] for s in site_list],
        "hosts_count": len(hosts_entries),
    }


def _read_manifest(zf: zipfile.ZipFile) -> dict:
    if "manifest.json" not in zf.namelist():
        raise ValueError("无效的配置包：缺少 manifest.json")
    manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
    if int(manifest.get("schema_version") or 0) != SCHEMA_VERSION:
        raise ValueError(f"不支持的配置包版本：{manifest.get('schema_version')}")
    return manifest


def _collect_needed_php(manifest: dict, site_items: list[dict]) -> list[str]:
    php_meta = manifest.get("php") or {}
    seen: list[str] = []
    for ver in list(php_meta.get("versions") or []) + [
        str(s.get("php") or "") for s in site_items
    ]:
        ver = str(ver or "").strip()
        if ver and ver not in seen:
            seen.append(ver)
    active = str(php_meta.get("active") or "").strip()
    if active and active not in seen:
        seen.append(active)
    return seen


def _read_sites_from_zip(zf: zipfile.ZipFile, names: list[str]) -> list[dict]:
    items: list[dict] = []
    for name in names:
        member = f"sites/{name}/site.json"
        if member not in zf.namelist():
            continue
        items.append(json.loads(zf.read(member).decode("utf-8")))
    return items


def inspect_backup(zip_path: str | Path) -> dict:
    """预览配置包内容以及与当前本地环境的差异/冲突。"""
    src = Path(zip_path)
    if not src.exists():
        raise FileNotFoundError(f"找不到配置包：{src}")

    php = PHPManager()
    nginx = NginxManager()
    sites = SiteManager()
    local_php = set(php.installed())
    local_sites = sites.list_sites()
    local_by_name = {s["name"]: s for s in local_sites}

    with zipfile.ZipFile(src, "r") as zf:
        manifest = _read_manifest(zf)
        site_items = _read_sites_from_zip(zf, list(manifest.get("sites") or []))
        hosts_entries = (
            json.loads(zf.read("hosts.json").decode("utf-8"))
            if "hosts.json" in zf.namelist()
            else []
        )
        cfg = (
            yaml.safe_load(zf.read("config.yaml").decode("utf-8")) or {}
            if "config.yaml" in zf.namelist()
            else {}
        )
        names_in_zip = set(zf.namelist())

    old_root = str((manifest.get("paths") or {}).get("root") or "")
    nginx_meta = manifest.get("nginx") or {}
    nginx_installed_local = nginx.installed()
    local_nginx_ver = nginx.version() if nginx_installed_local else None
    wanted_nginx = str(nginx_meta.get("version") or "")
    nginx_needed = bool(nginx_meta.get("installed"))

    needed_php = _collect_needed_php(manifest, site_items)
    php_rows = [
        {
            "version": ver,
            "installed_locally": ver in local_php,
            "has_profile": f"php_profiles/{ver}/php.ini" in names_in_zip,
        }
        for ver in needed_php
    ]

    site_rows = []
    for s in site_items:
        name = s["name"]
        host = str(s.get("host") or "").strip().lower()
        port = int(s.get("port") or 80)
        endpoint_owner = next(
            (
                other["name"]
                for other in local_sites
                if other["name"] != name
                and int(other.get("port", 0)) == port
                and str(other.get("host", "")).strip().lower() == host
            ),
            None,
        )
        site_rows.append(
            {
                "name": name,
                "host": s.get("host", ""),
                "port": port,
                "php": s.get("php", ""),
                "resolved_root": _resolve_site_root(s, old_root),
                "conflict_name": name in local_by_name,
                "conflict_endpoint": endpoint_owner,
            }
        )

    return {
        "path": str(src),
        "exported_at": manifest.get("exported_at", ""),
        "nginx": {
            "needed": nginx_needed,
            "version": wanted_nginx,
            "installed_locally": nginx_installed_local,
            "local_version": local_nginx_ver,
        },
        "php": php_rows,
        "php_active": (manifest.get("php") or {}).get("active", ""),
        "sites": site_rows,
        "hosts": hosts_entries,
        "ui": cfg.get("ui") or {},
    }


def import_backup(
    zip_path: str | Path,
    overwrite: bool = False,
    restore_hosts: bool = True,
    progress: Callable[[int, int, float, float], None] | None = None,
    cancel: Callable[[], bool] | None = None,
    on_step: Callable[[str], None] | None = None,
) -> dict:
    """导入配置包：自动下载缺失的 PHP / Nginx 版本（找不到精确版时回退最新稳定版）并还原配置。"""
    src = Path(zip_path)
    if not src.exists():
        raise FileNotFoundError(f"找不到配置包：{src}")

    def step(msg: str) -> None:
        if on_step:
            on_step(msg)

    with zipfile.ZipFile(src, "r") as zf:
        manifest = _read_manifest(zf)
        site_items = _read_sites_from_zip(zf, list(manifest.get("sites") or []))
        hosts_entries = (
            json.loads(zf.read("hosts.json").decode("utf-8"))
            if "hosts.json" in zf.namelist()
            else []
        )
        exported_cfg = (
            yaml.safe_load(zf.read("config.yaml").decode("utf-8")) or {}
            if "config.yaml" in zf.namelist()
            else {}
        )
        profiles = {
            ver: zf.read(f"php_profiles/{ver}/php.ini").decode("utf-8", errors="replace")
            for ver in _collect_needed_php(manifest, site_items)
            if f"php_profiles/{ver}/php.ini" in zf.namelist()
        }
        site_confs = {
            s["name"]: zf.read(f"sites/{s['name']}/site.conf").decode("utf-8", errors="replace")
            for s in site_items
            if f"sites/{s['name']}/site.conf" in zf.namelist()
        }

    php = PHPManager()
    nginx = NginxManager()
    sites = SiteManager()
    hosts = HostsManager()

    old_paths = manifest.get("paths") or {}
    old_root = str(old_paths.get("root") or "")
    old_php_dir = str(old_paths.get("php_versions_dir") or "")

    report: dict = {
        "nginx_installed": None,
        "php_installed": [],
        "fallbacks": [],
        "php_ini_restored": [],
        "php_ini_skipped": [],
        "sites_imported": [],
        "sites_skipped": [],
        "sites_conflicts": [],
        "hosts_added": [],
        "warnings": [],
    }

    # --- 1. Nginx 自动安装 ---
    nginx_meta = manifest.get("nginx") or {}
    if nginx_meta.get("installed"):
        wanted_nginx = str(nginx_meta.get("version") or "").strip()
        local_nginx_ver = nginx.version() if nginx.installed() else None
        need_nginx = (not nginx.installed()) or (
            overwrite and bool(wanted_nginx) and local_nginx_ver != wanted_nginx
        )
        if need_nginx:
            if nginx.running():
                raise RuntimeError("请先停止正在运行的 Nginx 再导入")
            installed_ver = None
            if wanted_nginx:
                step(f"正在下载并安装 Nginx {wanted_nginx}…")
                try:
                    installed_ver = nginx.install(wanted_nginx, progress=progress, cancel=cancel)
                except InterruptedError:
                    raise
                except Exception:  # noqa: BLE001 — 精确版本不可用时回退官方最新稳定版
                    installed_ver = None
            if installed_ver is None:
                stable = nginx.latest_stable()
                if not stable:
                    raise RuntimeError("找不到可用的 Nginx 稳定版本，请检查网络连接")
                stable_ver, stable_url = stable
                step(f"Nginx {wanted_nginx or '指定版本'} 不可用，改用最新稳定版 {stable_ver}…")
                installed_ver = nginx.install(
                    stable_ver, url=stable_url, progress=progress, cancel=cancel
                )
                if wanted_nginx and stable_ver != wanted_nginx:
                    report["fallbacks"].append(f"Nginx {wanted_nginx} -> {stable_ver}")
            report["nginx_installed"] = installed_ver

    # --- 2. PHP 自动下载 ---
    needed_php = _collect_needed_php(manifest, site_items)
    local_before = set(php.installed())
    missing = [v for v in needed_php if v not in local_before]
    available_php = php.available() if missing else {}

    version_map: dict[str, str] = {}
    newly_installed: set[str] = set()
    for wanted in needed_php:
        if cancel and cancel():
            raise InterruptedError("已取消导入")
        if wanted in local_before:
            version_map[wanted] = wanted
            continue
        target = _pick_php_target(wanted, available_php)
        if target in set(php.installed()):
            version_map[wanted] = target
        else:
            if target == wanted:
                step(f"正在下载并安装 PHP {target}…")
            else:
                step(f"PHP {wanted} 不可用，改用最新稳定版 {target}…")
            php.install(target, url=available_php[target], progress=progress, cancel=cancel)
            newly_installed.add(target)
            report["php_installed"].append(target)
            version_map[wanted] = target
        if target != wanted:
            report["fallbacks"].append(f"PHP {wanted} -> {target}")

    # --- 3. 恢复 php.ini ---
    for exported_ver, ini_text in profiles.items():
        actual_ver = version_map.get(exported_ver, exported_ver)
        target_ini = php.ini_path(actual_ver)
        if target_ini is None:
            continue
        if actual_ver not in newly_installed and not overwrite:
            report["php_ini_skipped"].append(actual_ver)
            continue
        old_ver_dir = str(Path(old_php_dir) / exported_ver) if old_php_dir else ""
        skipped = _apply_php_profile(
            target_ini, ini_text, old_ver_dir, old_root, target_ini.parent
        )
        report["php_ini_restored"].append(actual_ver)
        if skipped:
            report["warnings"].append(f"PHP {actual_ver} 已跳过不兼容扩展：{', '.join(skipped)}")

    # --- 4. 合并 config.yaml（active / majors / cgi_ports / ui） ---
    cfg = paths.load_config()
    php_cfg = cfg.setdefault("php", {})
    exp_php_cfg = (exported_cfg.get("php") or {}) if isinstance(exported_cfg, dict) else {}
    merged_majors = sorted(
        set(str(m) for m in (php_cfg.get("majors") or []))
        | set(str(m) for m in (exp_php_cfg.get("majors") or [])),
        key=_version_key,
        reverse=True,
    )
    if merged_majors:
        php_cfg["majors"] = merged_majors

    exp_ports = (manifest.get("php") or {}).get("cgi_ports") or {}
    ports_map: dict[str, int] = php_cfg.setdefault("cgi_ports", {})
    used_ports = {int(p) for p in ports_map.values()}
    for exported_ver, actual_ver in version_map.items():
        if actual_ver not in ports_map and exported_ver in exp_ports:
            candidate = int(exp_ports[exported_ver])
            if candidate not in used_ports:
                ports_map[actual_ver] = candidate
                used_ports.add(candidate)
    paths.save_config(cfg)

    for actual_ver in dict.fromkeys(version_map.values()):
        if actual_ver in set(php.installed()):
            php.cgi_port(actual_ver)

    exported_active = str((manifest.get("php") or {}).get("active") or "").strip()
    mapped_active = version_map.get(exported_active, exported_active)
    if mapped_active and mapped_active in set(php.installed()):
        if overwrite or not php.active():
            php.use(mapped_active)

    if overwrite and isinstance(exported_cfg.get("ui"), dict):
        cfg = paths.load_config()
        cfg["ui"] = dict(exported_cfg["ui"])
        paths.save_config(cfg)

    # --- 5. 恢复站点 ---
    step("正在还原站点配置…")
    for s in site_items:
        name = s["name"]
        resolved_root = _resolve_site_root(s, old_root)
        mapped_php = version_map.get(str(s.get("php") or ""), str(s.get("php") or ""))
        if not mapped_php or mapped_php not in set(php.installed()):
            mapped_php = php.active() or mapped_php
        port = int(s.get("port") or 80)
        host = str(s.get("host") or "127.0.0.1").strip() or "127.0.0.1"

        existing = sites.get(name)
        if existing is not None and not overwrite:
            report["sites_skipped"].append(name)
            continue

        # 检查同端口 + 同域名是否被别的本地站点占用
        try:
            sites._check_conflict(port, host, exclude=name)
        except ValueError as exc:
            report["sites_conflicts"].append(f"{name}: {exc}")
            report["warnings"].append(str(exc))
            continue

        Path(resolved_root).mkdir(parents=True, exist_ok=True)
        site_data = {
            "name": name,
            "host": host,
            "port": port,
            "root": resolved_root,
            "php": mapped_php,
        }
        folder = sites.sites_dir / name
        folder.mkdir(parents=True, exist_ok=True)
        sites._save_meta(name, site_data)
        cgi_port = cgi_port_for_version(mapped_php, php) if mapped_php else CGI_PORT_MIN
        if name in site_confs:
            conf_text = _patch_site_conf(site_confs[name], resolved_root, cgi_port, mapped_php)
        else:
            conf_text = sites.server_block(site_data)
        sites.write_conf(name, conf_text)
        report["sites_imported"].append(name)

    sites.write_nginx_conf()

    # --- 6. 恢复 hosts ---
    if restore_hosts and hosts_entries:
        step("正在还原 Hosts 记录…")
        existing_hosts = {(ip, h.lower()) for ip, h in hosts.entries()}
        for ip, host in hosts_entries:
            if (ip, str(host).lower()) in existing_hosts:
                continue
            try:
                hosts.add(str(ip), str(host))
                report["hosts_added"].append(host)
            except OSError:
                report["warnings"].append("写入系统 hosts 需要管理员权限，已跳过 hosts 恢复")
                break

    events.publish(
        "SUCCESS",
        "backup",
        f"配置导入完成：新增下载 PHP {len(report['php_installed'])} 个，导入站点 {len(report['sites_imported'])} 个",
    )
    return report
