"""版本滚动升级：每主版本只保留最新补丁版，旧版配置/依赖先继承再删。"""

from __future__ import annotations

import json

import pytest

from core.paths import load_config, save_config
from core.php_manager import PHPManager

TEMPLATE = """; php.ini-development
memory_limit = 128M
display_errors = On
;extension=curl
;extension=gd
;extension=mysqli
;extension=sqlite3
"""

OLD_EXTRA = """extension_dir = "ext"
memory_limit = 512M
opcache.enable = 1
error_log = "{OLD}/logs/php.log"
extension=curl
extension=gd
"""

NEW_EXTRA = """extension=sqlite3
"""


@pytest.fixture()
def versions(sandbox, fake_php):
    root = sandbox / "data" / "versions"
    old = fake_php["8.4.27"]
    other = fake_php["8.3.36"]
    new = root / "8.4.28"
    new.mkdir(parents=True)
    (new / "php.exe").write_text("", encoding="utf-8")
    (new / "php-cgi.exe").write_text("", encoding="utf-8")
    for d in (old, other, new):
        (d / "php.ini-development").write_text(TEMPLATE, encoding="utf-8")
        (d / "php.ini").write_text(TEMPLATE, encoding="utf-8")
    (old / "php.ini").write_text(
        TEMPLATE + "\n" + OLD_EXTRA.replace("{OLD}", str(old).replace("\\", "/")),
        encoding="utf-8",
    )
    (new / "php.ini").write_text(TEMPLATE + "\n" + NEW_EXTRA, encoding="utf-8")
    (old / "ext").mkdir(exist_ok=True)
    (new / "ext").mkdir(exist_ok=True)
    for name in ("curl", "gd", "sqlite3"):
        (new / "ext" / f"php_{name}.dll").write_bytes(b"")
    (old / "ext" / "php_redis.dll").write_bytes(b"fake dll")
    (old / "cacert.pem").write_text("cert", encoding="utf-8")
    (old / "news.txt").write_text("official file", encoding="utf-8")
    cfg = load_config()
    cfg["php"] = {
        "active": "8.4.27",
        "cgi_ports": {"8.4.27": 32904, "8.4.28": 32905, "8.3.36": 32903},
    }
    save_config(cfg)
    return {"root": root, "old": old, "new": new, "other": other}


def _add_site(sandbox, version, port):
    folder = sandbox / "data" / "sites" / "demo"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "site.json").write_text(
        json.dumps({
            "name": "demo", "host": "demo.local", "port": 8080,
            "root": str(sandbox / "www" / "demo"), "php": version,
        }),
        encoding="utf-8",
    )
    (folder / "site.conf").write_text(
        f"server {{\n    fastcgi_pass 127.0.0.1:{port};  # 用户手改保留\n}}\n",
        encoding="utf-8",
    )
    return folder


def test_build_plan_groups_by_major(versions):
    from core.version_pruner import build_plan

    plan = {g["major"]: g for g in build_plan()}
    assert plan["8.4"]["keep"] == "8.4.28"
    assert plan["8.4"]["remove"] == ["8.4.27"]
    assert plan["8.3"]["keep"] == "8.3.36"
    assert plan["8.3"]["remove"] == []


def test_inherit_merges_extensions_directives_and_files(versions):
    from core.version_pruner import inherit

    info = inherit("8.4.27", "8.4.28")
    text = (versions["new"] / "php.ini").read_text(encoding="utf-8")

    # 扩展取并集：旧版 curl/gd + 新版已开的 sqlite3 都在
    assert set(info["extensions"]) == {"curl", "gd", "sqlite3"}
    assert "extension=curl" in text and "extension=gd" in text
    assert "extension=sqlite3" in text
    assert ";extension=mysqli" in text, "两版都没开的扩展保持注释"
    # 只继承用户改过的指令，不把模板默认值当配置搬
    assert "memory_limit = 512M" in text
    assert "opcache.enable = 1" in text
    assert "extension_dir" in text
    assert info["directives"]["memory_limit"] == "512M"
    # 绝对路径改写到保留版本，不能指向即将删除的目录
    assert str(versions["old"]).replace("\\", "/") not in text
    assert str(versions["new"]).replace("\\", "/") in text
    # 额外依赖搬过去，官方文件不搬
    assert "ext/php_redis.dll" in info["files"]
    assert "cacert.pem" in info["files"]
    assert "news.txt" not in info["files"]
    assert (versions["new"] / "ext" / "php_redis.dll").exists()
    assert (versions["new"] / "cacert.pem").exists()
    assert not (versions["new"] / "news.txt").exists()
    # 可回滚的备份
    assert (versions["new"] / "php.ini.inherited-from-8.4.27.bak").exists()
    assert list(versions["new"].glob("php.ini.before-inherit-*"))


def test_inherit_skips_extension_without_dll(versions):
    """新版既没 DLL 也不是内置模块时，不写启用行（避免启动警告）。"""
    from core.version_pruner import inherit

    old = versions["old"]
    old_ini = TEMPLATE + "\n" + OLD_EXTRA.replace(
        "{OLD}", str(old).replace("\\", "/")
    ) + "extension=ghost\n"
    (old / "php.ini").write_text(old_ini, encoding="utf-8")

    info = inherit("8.4.27", "8.4.28")
    assert set(info["extensions"]) == {"curl", "gd", "sqlite3"}
    assert any("ghost" in s for s in info["skipped"])
    text = (versions["new"] / "php.ini").read_text(encoding="utf-8")
    assert "extension=ghost" not in text


def test_apply_extensions_deduplicates_repeated_lines():
    from core.version_pruner import _apply_extensions

    lines = ["extension=mysqli", "; note", "extension=mysqli", ";extension=curl"]
    out = _apply_extensions(lines, {"mysqli", "curl"})
    assert sum(1 for line in out if line == "extension=mysqli") == 1
    assert ";extension=mysqli" in out
    assert "extension=curl" in out


def test_inherit_rebinds_sites(sandbox, versions):
    from core.version_pruner import inherit

    folder = _add_site(sandbox, "8.4.27", 32904)
    info = inherit("8.4.27", "8.4.28")
    assert info["sites"] == ["demo"]
    site = json.loads((folder / "site.json").read_text(encoding="utf-8"))
    conf = (folder / "site.conf").read_text(encoding="utf-8")
    assert site["php"] == "8.4.28"
    assert "fastcgi_pass 127.0.0.1:32905;" in conf
    assert "# 用户手改保留" in conf


def test_normalize_removes_invalid_and_duplicate_extensions(versions):
    from core.version_pruner import normalize

    new = versions["new"]
    ini = new / "php.ini"
    ini.write_text(
        TEMPLATE + "\n" + NEW_EXTRA + "extension=ghost\nextension=sqlite3\n",
        encoding="utf-8",
    )
    result = normalize("8.4.28")
    text = ini.read_text(encoding="utf-8")
    assert not any(line.strip() == "extension=ghost" for line in text.splitlines())
    assert sum(1 for line in text.splitlines() if line.strip() == "extension=sqlite3") == 1
    assert any("ghost" in s for s in result["skipped"])
    assert list(new.glob("php.ini.before-normalize-*"))


def test_dry_run_changes_nothing(versions):
    from core.version_pruner import prune

    before = (versions["new"] / "php.ini").read_text(encoding="utf-8")
    reports = prune(dry_run=True)
    assert all(r["status"] == "预演" for r in reports)
    assert versions["old"].exists()
    assert (versions["new"] / "php.ini").read_text(encoding="utf-8") == before
    assert not list(versions["new"].glob("php.ini.before-inherit-*"))


def test_prune_inherits_then_removes(versions):
    from core.version_pruner import prune

    reports = prune()
    assert [r["status"] for r in reports] == ["已清理"]
    assert reports[0]["old"] == "8.4.27" and reports[0]["new"] == "8.4.28"
    assert not versions["old"].exists()
    assert versions["new"].exists() and versions["other"].exists()
    assert PHPManager().installed() == ["8.4.28", "8.3.36"]
    php_cfg = load_config()["php"]
    assert php_cfg["active"] == "8.4.28", "删当前版本要回退到保留版本"
    assert "8.4.27" not in php_cfg["cgi_ports"]


def test_inherit_failure_keeps_old_version(versions, monkeypatch):
    import core.version_pruner as vp

    def boom(*_a, **_kw):
        raise OSError("模拟继承失败")

    monkeypatch.setattr(vp, "inherit", boom)
    reports = vp.prune()
    assert reports[0]["status"] == "继承失败"
    assert versions["old"].exists(), "继承失败绝不能删旧版"
