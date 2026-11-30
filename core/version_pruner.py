"""PHP 版本滚动升级：每个主版本只保留最新补丁版，旧版配置/依赖继承到新版。

约定：同主版本（如 8.4.x）装了新补丁版后，旧补丁版直接删掉。但旧版里
用户开过的扩展、改过的 php.ini 指令、手动放进 ext/ 的第三方 DLL、以及
站点绑定的 PHP 版本和 fastcgi 端口，都要先继承到保留版本。

安全边界：继承（含备份）全部成功后才调用 PHPManager.remove()；任何一步
失败都保留旧版本目录，绝不留下「配置已搬走、旧版却还在」或反之的半成品。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from core.paths import load_config
from core.php_manager import PHPManager, _default_cgi_port, _version_key

_KEY_RE = re.compile(r"^\s*;?\s*([A-Za-z_][\w.]*)\s*=")
_ACTIVE_KEY_RE = re.compile(r"^\s*([A-Za-z_][\w.]*)\s*=\s*(.*)$")
_EXT_RE = re.compile(r"^(zend_)?extension\s*=\s*\"?([\w.-]+)\"?", re.IGNORECASE)
_FASTCGI_RE = re.compile(r"(fastcgi_pass\s+127\.0\.0\.1:)\d+(\s*;)", re.IGNORECASE)
_MULTI_VALUE_KEYS = {"extension", "zend_extension"}


def build_plan(php: PHPManager | None = None) -> list[dict]:
    """按主版本分组，返回 [{'major', 'keep', 'remove'}]，只算不删。"""
    php = php or PHPManager()
    groups: dict[str, list[str]] = {}
    for version in php.installed():
        major = ".".join(version.split(".")[:2])
        groups.setdefault(major, []).append(version)
    plan = []
    for major, versions in sorted(groups.items()):
        versions.sort(key=_version_key, reverse=True)
        plan.append({"major": major, "keep": versions[0], "remove": versions[1:]})
    return plan


def _settings(text: str) -> dict[str, str]:
    """解析生效（未注释）的单值指令；extension 这类多值指令单独处理。"""
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = _ACTIVE_KEY_RE.match(line)
        if not m:
            continue
        key = m.group(1).strip().lower()
        if key in _MULTI_VALUE_KEYS:
            continue
        out[key] = m.group(2).strip()
    return out


def _enabled_extensions(text: str) -> set[str]:
    out = set()
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith((";", "#")):
            continue
        m = _EXT_RE.match(s)
        if m and not m.group(1):  # zend_extension 保持原样，不参与并集
            out.add(m.group(2).lower())
    return out


def _apply_extensions(lines: list[str], merged: set[str]) -> list[str]:
    """把两版启用的扩展取并集写回新版：命中就启用，未命中的行保持原样。

    同一个扩展在模板里可能出现两次（示例区 + 扩展列表），IniEditor 也会把
    两处一起改成启用；这里只保留第一个启用行，其余重复行注释掉，避免 PHP
    启动时报 "Module already loaded"。
    """
    out: list[str] = []
    seen: set[str] = set()
    emitted: set[str] = set()
    for line in lines:
        probe = line.strip().lstrip(";").strip()
        m = _EXT_RE.match(probe)
        if m and not m.group(1):
            name = m.group(2).lower()
            seen.add(name)
            was_active = not line.strip().startswith((";", "#"))
            if name in merged:
                if name in emitted:
                    out.append(f";extension={name}")
                else:
                    out.append(f"extension={name}")
                    emitted.add(name)
            else:
                # 无效扩展（无 DLL / 已内置）原本是启用的就注掉，注释行保持原样
                out.append(f";extension={name}" if was_active else line)
            continue
        out.append(line)
    out.extend(f"extension={name}" for name in sorted(merged - seen))
    return out


def _apply_directives(lines: list[str], custom: dict[str, str]) -> list[str]:
    """用户自定义指令：命中已有行（含注释行）就替换，否则追加到末尾。"""
    out = list(lines)
    for key, value in custom.items():
        target = None
        for i, line in enumerate(out):
            m = _KEY_RE.match(line)
            if m and m.group(1).lower() == key:
                target = i
                break
        if target is None:
            out.append(f"{key} = {value}")
        else:
            out[target] = f"{key} = {value}"
    return out


def _replace_paths(value: str, old_dir: Path, new_dir: Path) -> str:
    """php.ini 里如果写了旧版本的绝对路径，删目录后就会失效，统一改写。"""
    for old, new in (
        (str(old_dir), str(new_dir)),
        (str(old_dir).replace("\\", "/"), str(new_dir).replace("\\", "/")),
    ):
        value = re.sub(re.escape(old), lambda _m, n=new: n, value, flags=re.IGNORECASE)
    return value


def _filter_extensions(
    old_dir: Path, new_dir: Path, merged: set[str], dry_run: bool
) -> tuple[set[str], list[str]]:
    """剔除新版里没有对应 DLL 的扩展行。

    PHP 8.4 把 bcmath / calendar 等编译进了核心，官方包不再带 DLL；旧版
    php.ini 里残留的 extension=bcmath 会报「Unable to load dynamic library」。
    用新版 php.exe -n -m（忽略 php.ini）拿到静态内置模块清单，能判断某个
    扩展是「本来就有」还是「真的缺文件」，两种情况都不必再写启用行。
    第三方 DLL 已由 _inherit_extra_files 搬到新版，会被保留。
    """
    builtin: set[str] = set()
    exe = new_dir / "php.exe"
    if exe.exists():
        try:
            out = subprocess.run(
                [str(exe), "-n", "-m"],
                cwd=str(new_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            builtin = {line.strip().lower() for line in out.stdout.splitlines()}
        except (OSError, subprocess.TimeoutExpired):
            pass

    ext_dir = new_dir / "ext"
    kept: set[str] = set()
    skipped: list[str] = []
    for name in sorted(merged):
        dll = f"php_{name}.dll"
        present = (ext_dir / dll).exists() or (
            dry_run and (old_dir / "ext" / dll).exists()
        )
        if present:
            kept.add(name)
        elif name in builtin:
            skipped.append(f"{name}（已内置于 PHP 核心）")
        else:
            skipped.append(f"{name}（缺少 {dll}）")
    return kept, skipped


def _inheritable(rel: Path) -> bool:
    """只搬用户额外装进来的依赖，官方文件（news.txt / snapshot.txt 等）不搬。"""
    parts = [p.lower() for p in rel.parts]
    name = rel.name.lower()
    if parts[0] in ("extras", ".git"):
        return False
    if name.startswith("php.ini"):
        return False
    if len(parts) >= 2 and parts[0] == "ext" and name.endswith(".dll"):
        return True
    if len(parts) == 1 and name.startswith("php_") and name.endswith(".dll"):
        return True
    if name in ("cacert.pem", "composer.phar"):
        return True
    return name.endswith((".pem", ".crt", ".cer"))


def _inherit_extra_files(old_dir: Path, new_dir: Path, dry_run: bool) -> list[str]:
    copied = []
    for src in sorted(old_dir.rglob("*")):
        if not src.is_file():
            continue
        rel = src.relative_to(old_dir)
        dst = new_dir / rel
        if dst.exists() or not _inheritable(rel):
            continue
        if not dry_run:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        copied.append(rel.as_posix())
    return copied


def _rebind_sites(php: PHPManager, old: str, new: str, dry_run: bool) -> list[str]:
    """站点若绑在被删版本上，改绑保留版本并同步 site.conf 里的 fastcgi 端口。

    只替换 fastcgi_pass 那一行，用户手改过的其它片段保持不动。
    """
    from core.site_manager import SiteManager

    sites = SiteManager()
    ports = (load_config().get("php", {}) or {}).get("cgi_ports", {}) or {}
    old_port = int(ports.get(old) or _default_cgi_port(old))
    if ports.get(new):
        new_port = int(ports[new])
    elif dry_run:
        new_port = _default_cgi_port(new)  # 预演不能分配端口写配置
    else:
        new_port = php.cgi_port(new)
    changed: list[str] = []
    for site in sites.list_sites():
        bound = site.get("php") == old or int(site.get("cgi_port") or 0) == old_port
        if not bound:
            continue
        name = site["name"]
        if not dry_run:
            site["php"] = new
            if site.get("cgi_port"):
                site["cgi_port"] = new_port
            (sites.sites_dir / name / "site.json").write_text(
                json.dumps(site, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            conf = sites.conf_path(name)
            if conf.exists():
                text = conf.read_text(encoding="utf-8", errors="replace")
                replaced, n = _FASTCGI_RE.subn(
                    lambda m, p=new_port: f"{m.group(1)}{p}{m.group(2)}", text
                )
                if n:
                    with conf.open("w", encoding="utf-8", newline="") as f:
                        f.write(replaced)
        changed.append(name)
    return changed


def inherit(
    old: str, new: str, php: PHPManager | None = None, dry_run: bool = False
) -> dict:
    """把旧版的用户配置与额外依赖继承到新版，返回继承报告。

    - 扩展：两版启用集合取并集（新版已经勾过的不会被旧版覆盖掉）
    - 指令：以旧版自带模板 php.ini-development 为基准，只搬「用户改过」的项
    - 路径：值里指向旧版本目录的绝对路径改写到新版本目录
    - 依赖：ext/ 下新版缺失的 DLL、CA 证书、composer.phar 等额外文件复制过去
    - 站点：绑在旧版本的站点改绑新版，site.conf 的 fastcgi 端口同步
    """
    php = php or PHPManager()
    old_dir = php.versions_dir / old
    new_dir = php.versions_dir / new
    # 已安装版本都有 php.ini；这里不调 ini_path()（它可能复制模板写盘，
    # 预演模式下不应产生任何副作用）。
    old_ini = old_dir / "php.ini"
    new_ini = new_dir / "php.ini"
    if not old_ini.exists() or not new_ini.exists():
        raise FileNotFoundError(f"找不到 PHP {old} / {new} 的 php.ini")
    old_text = old_ini.read_text(encoding="utf-8", errors="replace")
    new_text = new_ini.read_text(encoding="utf-8", errors="replace")

    template = old_dir / "php.ini-development"
    baseline = _settings(
        template.read_text(encoding="utf-8", errors="replace")
    ) if template.exists() else {}
    custom = {
        key: _replace_paths(value, old_dir, new_dir)
        for key, value in _settings(old_text).items()
        if baseline.get(key) != value
    }
    # 先搬依赖文件，再决定哪些扩展行可写：第三方 DLL 这时已经在新版里了
    files = _inherit_extra_files(old_dir, new_dir, dry_run)
    merged = _enabled_extensions(old_text) | _enabled_extensions(new_text)
    kept, skipped = _filter_extensions(old_dir, new_dir, merged, dry_run)
    lines = _apply_directives(_apply_extensions(new_text.splitlines(), kept), custom)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = new_dir / f"php.ini.before-inherit-{stamp}"
    snapshot = new_dir / f"php.ini.inherited-from-{old}.bak"
    if not dry_run:
        shutil.copy2(new_ini, backup)
        shutil.copy2(old_ini, snapshot)
        # Python 3.9 的 Path.write_text 没有 newline 参数，和 IniEditor 一致用 open
        with new_ini.open("w", encoding="utf-8", newline="") as f:
            f.write("\n".join(lines) + "\n")
    return {
        "old": old,
        "new": new,
        "extensions": sorted(kept),
        "skipped": skipped,
        "directives": custom,
        "files": files,
        "sites": _rebind_sites(php, old, new, dry_run),
        "backup": str(backup),
        "snapshot": str(snapshot),
    }


def normalize(version: str, php: PHPManager | None = None, dry_run: bool = False) -> dict:
    """单独校正某个版本：去掉没有 DLL / 已内置的 extension 行并去重。

    继承旧配置后（或历史上手工勾过不存在的扩展）可能残留这类行，PHP 启动
    会报 Unable to load dynamic library。保留版本调用一次即可，写前自动备份。
    """
    php = php or PHPManager()
    version_dir = php.versions_dir / version
    ini = version_dir / "php.ini"
    if not ini.exists():
        raise FileNotFoundError(f"找不到 PHP {version} 的 php.ini")
    text = ini.read_text(encoding="utf-8", errors="replace")
    kept, skipped = _filter_extensions(
        version_dir, version_dir, _enabled_extensions(text), dry_run
    )
    lines = _apply_extensions(text.splitlines(), kept)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = version_dir / f"php.ini.before-normalize-{stamp}"
    if not dry_run:
        shutil.copy2(ini, backup)
        with ini.open("w", encoding="utf-8", newline="") as f:
            f.write("\n".join(lines) + "\n")
    return {"version": version, "extensions": sorted(kept), "skipped": skipped, "backup": str(backup)}


def prune(
    major: str | None = None, php: PHPManager | None = None, dry_run: bool = False
) -> list[dict]:
    """执行清理：每个主版本只保留最新补丁版，返回逐项报告。

    dry_run=True 时只算继承结果，不写文件、不改站点、不删目录。
    继承失败的旧版本会被保留，不会被删除。
    """
    php = php or PHPManager()
    reports: list[dict] = []
    for group in build_plan(php):
        if major and group["major"] != major:
            continue
        keep = group["keep"]
        for old in group["remove"]:
            try:
                info = inherit(old, keep, php, dry_run=dry_run)
            except Exception as exc:  # noqa: BLE001 — 继承失败必须保留旧版
                reports.append({"old": old, "keep": keep, "status": "继承失败", "error": str(exc)})
                continue
            if dry_run:
                reports.append({**info, "status": "预演", "stopped": []})
                continue
            try:
                stopped = php.remove(old)
            except Exception as exc:  # noqa: BLE001 — 旧版保留，可重试
                reports.append({**info, "status": "删除失败", "error": str(exc), "stopped": []})
                continue
            reports.append({**info, "status": "已清理", "stopped": stopped})
    return reports
