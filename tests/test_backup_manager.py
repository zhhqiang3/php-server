"""配置导出 / 导入与自动下载回退测试。"""

from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path

import pytest


def _stub_nginx_installed(monkeypatch, versions_dir: Path, version: str = "1.31.8"):
    import core.nginx_manager as nm

    nginx_dir = versions_dir.parent / "nginx"
    nginx_dir.mkdir(parents=True, exist_ok=True)
    (nginx_dir / "nginx.exe").write_text("", encoding="utf-8")
    monkeypatch.setattr(nm.NginxManager, "version", lambda self: version)
    monkeypatch.setattr(nm.NginxManager, "running", lambda self: False)


def _reset_sandbox_env(sandbox: Path) -> None:
    """模拟全新环境：清空 config.yaml、data/versions、data/nginx、data/sites、data/www。"""
    for rel in ("config", "data"):
        p = sandbox / rel
        if p.exists():
            shutil.rmtree(p)


def test_nginx_latest_stable_parses_stable_section(sandbox, monkeypatch):
    import core.nginx_manager as nm

    html = """
    <h4>Mainline version</h4>
    <a href="/download/nginx-1.31.8.zip">nginx/Windows-1.31.8</a>
    <h4>Stable version</h4>
    <a href="/download/nginx-1.28.1.zip">nginx/Windows-1.28.1</a>
    <h4>Legacy versions</h4>
    <a href="/download/nginx-1.26.3.zip">nginx/Windows-1.26.3</a>
    """

    class _Resp:
        text = html

    monkeypatch.setattr(nm.requests, "get", lambda *a, **k: _Resp())
    assert nm.NginxManager().latest_stable() == (
        "1.28.1",
        "https://nginx.org/download/nginx-1.28.1.zip",
    )


def test_export_backup_only_contains_configs(sandbox, fake_php, monkeypatch):
    import core.backup_manager as bm
    from core.site_manager import SiteManager

    _stub_nginx_installed(monkeypatch, sandbox / "data" / "versions", "1.31.8")
    www = sandbox / "data" / "www"
    www.mkdir(parents=True, exist_ok=True)
    (www / "secret-large-app.php").write_text("<?php echo 1;", encoding="utf-8")

    sites = SiteManager()
    sites.add("demo", "demo.local", 80, str(www), "8.3.36")

    out = sandbox / "backup.zip"
    summary = bm.export_backup(out)
    assert out.exists()
    assert summary["sites"] == ["demo"]
    assert set(summary["php_versions"]) == {"8.3.36", "8.4.27"}
    assert summary["nginx_version"] == "1.31.8"

    with zipfile.ZipFile(out, "r") as zf:
        names = set(zf.namelist())
        assert "manifest.json" in names
        assert "config.yaml" in names
        assert "hosts.json" in names
        assert "php_profiles/8.3.36/php.ini" in names
        assert "sites/demo/site.json" in names
        assert "sites/demo/site.conf" in names
        # 不应打包二进制或网站目录
        assert not any(n.startswith("www/") for n in names)
        assert not any(n.endswith((".exe", ".dll")) for n in names)
        site_json = json.loads(zf.read("sites/demo/site.json").decode("utf-8"))
        assert site_json["root_rel"] == "data/www"


def test_import_auto_downloads_missing_versions_and_restores_configs(
    sandbox, fake_php, monkeypatch
):
    import core.backup_manager as bm
    import core.nginx_manager as nm
    import core.php_manager as pm
    from core.php_manager import PHPManager
    from core.site_manager import SiteManager

    _stub_nginx_installed(monkeypatch, sandbox / "data" / "versions", "1.31.8")
    (fake_php["8.3.36"] / "php.ini").write_text(
        'extension_dir = "ext"\nmemory_limit = 512M\nextension=curl\n',
        encoding="utf-8",
    )
    (fake_php["8.3.36"] / "ext").mkdir(exist_ok=True)
    (fake_php["8.3.36"] / "ext" / "php_curl.dll").write_text("", encoding="utf-8")

    www = sandbox / "data" / "www"
    sites = SiteManager()
    sites.add("demo", "demo.local", 80, str(www), "8.3.36")
    # 模拟用户手改 site.conf
    conf = sites.read_conf("demo") + "\n# custom-rule-marker\n"
    sites.write_conf("demo", conf)

    zip_path = sandbox / "export.zip"
    bm.export_backup(zip_path)

    # 模拟全新空环境
    _reset_sandbox_env(sandbox)

    monkeypatch.setattr(
        pm.PHPManager,
        "available",
        lambda self, refresh=True: {
            "8.4.27": "https://example/php-8.4.27.zip",
            "8.3.36": "https://example/php-8.3.36.zip",
        },
    )

    def fake_php_install(self, version, url=None, progress=None, cancel=None):
        d = self.versions_dir / version
        (d / "ext").mkdir(parents=True, exist_ok=True)
        (d / "php.exe").write_text("", encoding="utf-8")
        (d / "php-cgi.exe").write_text("", encoding="utf-8")
        (d / "ext" / "php_curl.dll").write_text("", encoding="utf-8")
        (d / "php.ini").write_text(
            'extension_dir = "ext"\nmemory_limit = 128M\n;extension=curl\n',
            encoding="utf-8",
        )
        return version

    def fake_nginx_install(self, version, url=None, progress=None, cancel=None):
        self.prefix.mkdir(parents=True, exist_ok=True)
        (self.prefix / "nginx.exe").write_text("", encoding="utf-8")
        self.sites.write_nginx_conf()
        return version

    monkeypatch.setattr(pm.PHPManager, "install", fake_php_install)
    monkeypatch.setattr(nm.NginxManager, "install", fake_nginx_install)
    monkeypatch.setattr(nm.NginxManager, "version", lambda self: "1.31.8")

    steps: list[str] = []
    report = bm.import_backup(zip_path, restore_hosts=False, on_step=steps.append)

    assert report["nginx_installed"] == "1.31.8"
    assert set(report["php_installed"]) == {"8.3.36", "8.4.27"}
    assert report["sites_imported"] == ["demo"]
    assert any("PHP 8.3.36" in s for s in steps)

    ini_text = (PHPManager().versions_dir / "8.3.36" / "php.ini").read_text(encoding="utf-8")
    assert "memory_limit = 512M" in ini_text
    assert "\nextension=curl" in ini_text

    restored_site = SiteManager().get("demo")
    assert restored_site is not None
    assert restored_site["php"] == "8.3.36"
    assert "# custom-rule-marker" in SiteManager().read_conf("demo")


def test_import_fallback_to_latest_stable_when_exact_missing(
    sandbox, fake_php, monkeypatch
):
    import core.backup_manager as bm
    import core.nginx_manager as nm
    import core.php_manager as pm
    from core.site_manager import SiteManager

    # 构造带旧小版本号（8.3.10 与 nginx 1.25.0）的配置包
    _stub_nginx_installed(monkeypatch, sandbox / "data" / "versions", "1.25.0")
    sites = SiteManager()
    sites.add("legacy", "legacy.local", 80, str(sandbox / "data" / "www"), "8.3.36")
    zip_path = sandbox / "legacy.zip"
    bm.export_backup(zip_path)

    # 改写 manifest 中的版本号为官网已无的旧补丁版 8.3.10
    with zipfile.ZipFile(zip_path, "r") as zin:
        manifest = json.loads(zin.read("manifest.json").decode("utf-8"))
        manifest["php"]["versions"] = ["8.3.10"]
        manifest["php"]["active"] = "8.3.10"
        site_json = json.loads(zin.read("sites/legacy/site.json").decode("utf-8"))
        site_json["php"] = "8.3.10"
        patched = sandbox / "legacy-patched.zip"
        with zipfile.ZipFile(patched, "w") as zout:
            for item in zin.infolist():
                if item.filename == "manifest.json":
                    zout.writestr("manifest.json", json.dumps(manifest))
                elif item.filename == "sites/legacy/site.json":
                    zout.writestr("sites/legacy/site.json", json.dumps(site_json))
                else:
                    zout.writestr(item.filename, zin.read(item.filename))

    _reset_sandbox_env(sandbox)

    monkeypatch.setattr(
        pm.PHPManager,
        "available",
        lambda self, refresh=True: {"8.3.36": "https://example/php-8.3.36.zip"},
    )

    def fake_php_install(self, version, url=None, progress=None, cancel=None):
        d = self.versions_dir / version
        d.mkdir(parents=True, exist_ok=True)
        (d / "php.exe").write_text("", encoding="utf-8")
        (d / "php-cgi.exe").write_text("", encoding="utf-8")
        (d / "php.ini").write_text('extension_dir = "ext"\n', encoding="utf-8")
        return version

    def fake_nginx_install(self, version, url=None, progress=None, cancel=None):
        if version == "1.25.0":
            raise RuntimeError("404 Not Found")
        self.prefix.mkdir(parents=True, exist_ok=True)
        (self.prefix / "nginx.exe").write_text("", encoding="utf-8")
        self.sites.write_nginx_conf()
        return version

    monkeypatch.setattr(pm.PHPManager, "install", fake_php_install)
    monkeypatch.setattr(nm.NginxManager, "install", fake_nginx_install)
    monkeypatch.setattr(
        nm.NginxManager,
        "latest_stable",
        lambda self: ("1.28.1", "https://nginx.org/download/nginx-1.28.1.zip"),
    )

    report = bm.import_backup(patched, restore_hosts=False)
    assert report["nginx_installed"] == "1.28.1"
    assert report["php_installed"] == ["8.3.36"]
    assert "Nginx 1.25.0 -> 1.28.1" in report["fallbacks"]
    assert "PHP 8.3.10 -> 8.3.36" in report["fallbacks"]
    assert SiteManager().get("legacy")["php"] == "8.3.36"


def test_import_conflict_skip_by_default_and_overwrite_with_backup(
    sandbox, fake_php, monkeypatch
):
    import core.backup_manager as bm
    from core.site_manager import SiteManager

    # 准备导出包：demo 端口 80，PHP 8.3.36 memory_limit=512M
    (fake_php["8.3.36"] / "php.ini").write_text(
        'extension_dir = "ext"\nmemory_limit = 512M\n',
        encoding="utf-8",
    )
    sites = SiteManager()
    sites.add("demo", "demo.local", 80, str(sandbox / "data" / "www"), "8.3.36")
    zip_path = sandbox / "conflict.zip"
    bm.export_backup(zip_path)

    # 修改本地环境：demo 端口改为 8080，memory_limit 改为 256M
    sites.update("demo", host="local.test", port=8080, regenerate=True)
    (fake_php["8.3.36"] / "php.ini").write_text(
        'extension_dir = "ext"\nmemory_limit = 256M\n',
        encoding="utf-8",
    )

    # 默认 overwrite=False：跳过冲突，保留本地
    rep_skip = bm.import_backup(zip_path, overwrite=False, restore_hosts=False)
    assert rep_skip["sites_skipped"] == ["demo"]
    assert "8.3.36" in rep_skip["php_ini_skipped"]
    assert SiteManager().get("demo")["port"] == 8080
    assert "memory_limit = 256M" in (fake_php["8.3.36"] / "php.ini").read_text(encoding="utf-8")

    # overwrite=True：自动备份 php.ini 后覆盖
    rep_ow = bm.import_backup(zip_path, overwrite=True, restore_hosts=False)
    assert rep_ow["sites_imported"] == ["demo"]
    assert "8.3.36" in rep_ow["php_ini_restored"]
    assert SiteManager().get("demo")["port"] == 80
    assert "memory_limit = 512M" in (fake_php["8.3.36"] / "php.ini").read_text(encoding="utf-8")
    assert list(fake_php["8.3.36"].glob("php.ini.before-import-*"))


def test_import_dialog_preview_and_default_checkboxes(qapp, sandbox, fake_php):
    pytest.importorskip("PyQt6")
    import core.backup_manager as bm
    from core.site_manager import SiteManager
    from gui.import_dialog import ImportDialog

    sites = SiteManager()
    sites.add("demo", "demo.local", 80, str(sandbox / "data" / "www"), "8.3.36")
    zip_path = sandbox / "dlg.zip"
    bm.export_backup(zip_path)

    dlg = ImportDialog(zip_path)
    assert dlg.overwrite_check.isChecked() is False
    assert "demo" in dlg.summary.toPlainText()
    assert "8.3.36" in dlg.summary.toPlainText()


def test_import_restores_hosts_in_ip_then_domain_order(sandbox, fake_php, monkeypatch):
    """恢复 hosts 时参数顺序必须为 (ip, host)，不能写反。"""
    import core.backup_manager as bm
    from core.hosts_manager import HostsManager
    from core.paths import load_config, save_config

    hosts_file = sandbox / "hosts"
    hosts_file.write_text("127.0.0.1 localhost\n", encoding="utf-8")
    cfg = load_config()
    cfg["hosts"] = {"path": str(hosts_file)}
    save_config(cfg)

    HostsManager().add("127.0.0.1", "demo.local")
    zip_path = sandbox / "hosts-backup.zip"
    bm.export_backup(zip_path)

    # 清空本地 hosts 记录后重新导入
    hosts_file.write_text("127.0.0.1 localhost\n", encoding="utf-8")
    assert HostsManager().entries() == []

    report = bm.import_backup(zip_path, restore_hosts=True)
    assert report["hosts_added"] == ["demo.local"]
    assert HostsManager().entries() == [("127.0.0.1", "demo.local")]

