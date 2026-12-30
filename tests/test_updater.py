"""版本更新方案单元测试与 GUI 交互测试。"""

from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path

import pytest

from core import paths
from core.version import APP_VERSION


def _make_fake_exe(payload: bytes = b"MZ\x90\x00" + b"LanStackTestExe" * 64) -> bytes:
    return payload


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_version_comparison():
    from core import updater

    assert updater.is_newer_version("v0.3.2", "0.3.1")
    assert updater.is_newer_version("0.4.0", "0.3.99")
    assert updater.is_newer_version("0.3.2", "0.3.2-beta.1")
    assert not updater.is_newer_version("v0.3.1", "0.3.1")
    assert not updater.is_newer_version("0.3.1.0", "0.3.1")
    assert not updater.is_newer_version("0.3.0", "0.3.1")


def test_update_settings_persistence_and_install_dir(sandbox):
    from core import updater

    defaults = updater.load_update_settings()
    assert defaults.check_on_startup is True
    assert defaults.auto_download is False
    assert defaults.install_dir == ""
    assert updater.effective_install_dir() == sandbox.resolve()

    custom = sandbox / "custom-dir"
    saved = updater.save_update_settings(
        check_on_startup=False,
        auto_download=True,
        install_dir=custom,
    )
    assert saved.check_on_startup is False
    assert saved.auto_download is True
    assert saved.install_dir == str(custom)
    assert updater.effective_install_dir() == custom.resolve()

    reset = updater.save_update_settings(install_dir="")
    assert reset.install_dir == ""
    assert updater.effective_install_dir() == sandbox.resolve()


def test_check_for_update_picks_exe_and_zip(sandbox, monkeypatch):
    from core import updater

    class _Resp:
        def __init__(self, payload: dict):
            self._payload = payload
            self.status_code = 200
            self.text = ""

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    monkeypatch.setattr(
        updater.requests,
        "get",
        lambda *_a, **_kw: _Resp(
            {
                "tag_name": "v9.9.0",
                "name": "LanStack v9.9.0",
                "body": "- Feature A\n- Fix B",
                "published_at": "2026-12-08T12:00:00Z",
                "html_url": "https://github.com/zhhqiang3/php-server/releases/tag/v9.9.0",
                "assets": [
                    {
                        "name": "source.tar.gz",
                        "browser_download_url": "https://example.com/src.tar.gz",
                        "size": 100,
                    },
                    {
                        "name": "php-server.exe",
                        "browser_download_url": "https://example.com/php-server.exe",
                        "size": 2048,
                        "digest": "sha256:abc123",
                    },
                ],
            }
        ),
    )

    res = updater.check_for_update("0.3.1")
    assert res.has_update is True
    assert res.release is not None
    assert res.release.version == "9.9.0"
    assert res.release.asset_name == "php-server.exe"
    assert res.release.sha256 == "abc123"
    assert res.release.asset_size == 2048

    # 同版本应判为无更新；仅提供 zip 时也能选中 zip 资源
    monkeypatch.setattr(
        updater.requests,
        "get",
        lambda *_a, **_kw: _Resp(
            {
                "tag_name": f"v{APP_VERSION}",
                "assets": [
                    {
                        "name": f"lanstack-v{APP_VERSION}.zip",
                        "browser_download_url": "https://example.com/lanstack.zip",
                        "size": 512,
                    }
                ],
            }
        ),
    )
    same = updater.check_for_update(APP_VERSION)
    assert same.has_update is False
    assert same.release is not None
    assert same.release.asset_name.endswith(".zip")


def test_check_for_update_rate_limit_falls_back_to_release_page(sandbox, monkeypatch):
    """API 限流（403 rate limit）时应退回 releases/latest 网页解析版本号。"""
    import re as _re
    from pathlib import Path as _P

    from core import updater

    class _RateLimitedResp:
        status_code = 403
        text = '{"message": "API rate limit exceeded for 127.0.0.1."}'

        def raise_for_status(self):
            raise RuntimeError("403 rate limit")

        def json(self):
            return {}

    class _PageResp:
        url = "https://github.com/zhhqiang3/php-server/releases/tag/v9.9.9"

        def raise_for_status(self):
            return None

    def fake_get(url, **_kw):
        if "api.github.com" in url:
            return _RateLimitedResp()
        assert "releases/latest" in url
        return _PageResp()

    monkeypatch.setattr(updater.requests, "get", fake_get)
    res = updater.check_for_update("0.3.4")
    assert res.has_update is True
    assert res.release is not None
    assert res.release.version == "9.9.9"
    assert res.release.asset_url == ""  # 网页兜底拿不到 asset，只能引导去下载页
    assert res.release.html_url.endswith("v9.9.9")

    # 网页也失败时抛出原始错误
    monkeypatch.setattr(updater.requests, "get", lambda url, **kw: (_ for _ in ()).throw(
        __import__("requests").RequestException("network down")))
    with pytest.raises(Exception):
        updater.check_for_update("0.3.4")


def test_download_update_verifies_pe_sha256_and_uses_cache(sandbox, monkeypatch):
    from core import updater

    payload = _make_fake_exe()
    rel = updater.ReleaseInfo(
        version="0.3.2",
        tag_name="v0.3.2",
        name="v0.3.2",
        notes="",
        published_at="",
        html_url="https://example.com/rel",
        asset_name="php-server.exe",
        asset_url="https://example.com/php-server.exe",
        asset_size=len(payload),
        sha256=_sha256(payload),
    )

    calls = 0

    def fake_download(url, dest, progress=None, cancel=None):
        nonlocal calls
        calls += 1
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload)
        if progress:
            progress(len(payload), len(payload), 1024.0, 0.0)
        return dest

    monkeypatch.setattr(updater, "download", fake_download)
    first = updater.download_update(rel)
    assert first.is_file()
    assert calls == 1

    # 第二次直接命中已校验缓存
    second = updater.download_update(rel)
    assert second == first
    assert calls == 1

    # 损坏的 SHA256 应拒绝并清理坏包
    bad_rel = updater.ReleaseInfo(
        **{**rel.__dict__, "version": "0.3.3", "sha256": "0" * 64}
    )
    with pytest.raises(RuntimeError, match="校验失败"):
        updater.download_update(bad_rel)
    assert not updater.package_path_for(bad_rel).exists()

    # 非 PE 文件头也应拒绝
    monkeypatch.setattr(
        updater,
        "download",
        lambda url, dest, progress=None, cancel=None: (
            dest.parent.mkdir(parents=True, exist_ok=True),
            dest.write_bytes(b"<html>not an exe</html>"),
            dest,
        )[-1],
    )
    html_rel = updater.ReleaseInfo(
        **{**rel.__dict__, "version": "0.3.4", "asset_size": 0, "sha256": ""}
    )
    with pytest.raises(RuntimeError, match="校验失败"):
        updater.download_update(html_rel)


def test_install_update_direct_exe_to_custom_dir_and_copy_config(sandbox):
    from core import updater

    paths.save_config({"ui": {"language": "en"}})
    site_conf = sandbox / "data" / "sites" / "demo.conf"
    site_conf.parent.mkdir(parents=True, exist_ok=True)
    site_conf.write_text("server {}", encoding="utf-8")

    pkg = sandbox / "data" / "updates" / "0.3.2" / "php-server.exe"
    pkg.parent.mkdir(parents=True, exist_ok=True)
    payload = _make_fake_exe(b"MZ" + b"NEW_VERSION_BIN" * 20)
    pkg.write_bytes(payload)

    target_dir = sandbox / "installed_v032"
    res = updater.install_update(
        pkg,
        target_dir,
        copy_config=True,
        relaunch=False,
        launch_detached=False,
    )
    assert res.mode == "direct"
    assert res.needs_restart is False
    assert (target_dir / "php-server.exe").read_bytes() == payload
    assert (target_dir / "config" / "config.yaml").exists()
    assert (target_dir / "data" / "sites" / "demo.conf").read_text(encoding="utf-8") == "server {}"
    assert res.copied_config_files == 2


def test_install_update_zip_protects_user_data_and_blocks_zip_slip(sandbox):
    from core import updater

    target_dir = sandbox / "zip_target"
    existing_cfg = target_dir / "config" / "config.yaml"
    existing_cfg.parent.mkdir(parents=True, exist_ok=True)
    existing_cfg.write_text("ui:\n  language: ja\n", encoding="utf-8")

    pkg = sandbox / "data" / "updates" / "0.3.2" / "lanstack-v0.3.2.zip"
    pkg.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(pkg, "w") as zf:
        zf.writestr("lanstack-v0.3.2/php-server.exe", _make_fake_exe(b"MZ_ZIP_EXE"))
        zf.writestr("lanstack-v0.3.2/config/config.yaml", "ui:\n  language: en\n")
        zf.writestr("lanstack-v0.3.2/README.md", "# Updated")

    res = updater.install_update(
        pkg,
        target_dir,
        relaunch=False,
        launch_detached=False,
    )
    assert res.mode == "direct"
    assert (target_dir / "php-server.exe").read_bytes() == b"MZ_ZIP_EXE"
    assert (target_dir / "README.md").read_text(encoding="utf-8") == "# Updated"
    # 目标目录原有 config.yaml 不得被压缩包覆盖
    assert "language: ja" in existing_cfg.read_text(encoding="utf-8")

    evil_zip = sandbox / "evil.zip"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../../outside.txt", "pwn")
    evil_zip.write_bytes(buf.getvalue())
    with pytest.raises(ValueError, match="不安全路径"):
        updater.install_update(evil_zip, target_dir, relaunch=False, launch_detached=False)


def test_install_update_self_replace_generates_ps1_helper(sandbox, monkeypatch):
    from core import updater

    target_dir = sandbox / "app_home"
    target_dir.mkdir(parents=True, exist_ok=True)
    running_exe = target_dir / "php-server.exe"
    running_exe.write_bytes(_make_fake_exe(b"MZ_OLD"))

    monkeypatch.setattr(updater.sys, "frozen", True, raising=False)
    monkeypatch.setattr(updater.sys, "executable", str(running_exe), raising=False)

    new_pkg = sandbox / "data" / "updates" / "0.3.2" / "php-server.exe"
    new_pkg.parent.mkdir(parents=True, exist_ok=True)
    new_pkg.write_bytes(_make_fake_exe(b"MZ_NEW"))

    res = updater.install_update(
        new_pkg,
        target_dir,
        relaunch=True,
        launch_detached=False,
    )
    assert res.mode == "self_replace"
    assert res.needs_restart is True
    assert res.helper_script is not None and res.helper_script.is_file()
    ps_text = res.helper_script.read_text(encoding="utf-8-sig")
    assert "Copy-Item" in ps_text
    assert "Start-Process" in ps_text
    assert str(target_dir) in ps_text


def test_settings_page_update_controls_and_auto_download_flow(qapp, sandbox, monkeypatch):
    pytest.importorskip("PyQt6")
    from PyQt6.QtCore import QEventLoop, QTimer

    from core import updater
    from gui.settings_page import SettingsPage

    page = SettingsPage()
    assert page.startup_check_switch.isChecked() is True
    assert page.auto_download_switch.isChecked() is False

    page.startup_check_switch.click()
    page.auto_download_switch.click()
    saved = updater.load_update_settings()
    assert saved.check_on_startup is False
    assert saved.auto_download is True

    # 模拟启动检查发现新版且开启了自动下载
    payload = _make_fake_exe()
    rel = updater.ReleaseInfo(
        version="0.3.2",
        tag_name="v0.3.2",
        name="v0.3.2",
        notes="New release",
        published_at="",
        html_url="https://example.com/rel",
        asset_name="php-server.exe",
        asset_url="https://example.com/php-server.exe",
        asset_size=len(payload),
        sha256=_sha256(payload),
    )

    def fake_dl_update(release, progress=None, cancel=None):
        dest = updater.package_path_for(release)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload)
        if progress:
            progress(len(payload), len(payload), 2048.0, 0.0)
        return dest

    monkeypatch.setattr(updater, "download_update", fake_dl_update)

    ready_releases = []
    loop = QEventLoop()
    page.startup_update_downloaded.connect(lambda r: (ready_releases.append(r), loop.quit()))
    QTimer.singleShot(2000, loop.quit)

    page._check_from_startup = True
    page._on_check_finished(
        updater.UpdateCheckResult(
            current_version=APP_VERSION,
            has_update=True,
            release=rel,
            checked_at="2026-12-08 12:00:00",
        )
    )
    if not ready_releases:
        loop.exec()

    assert len(ready_releases) == 1
    assert ready_releases[0].version == "0.3.2"
    assert page._update_state == "ready"
    assert not page.install_update_btn.isHidden()


def test_update_dialog_installs_to_custom_dir(qapp, sandbox, monkeypatch):
    pytest.importorskip("PyQt6")
    from PyQt6.QtCore import QEventLoop, QTimer
    from PyQt6.QtWidgets import QMessageBox

    from core import updater
    from gui.update_dialog import UpdateDialog

    paths.save_config({"ui": {"language": "zh-CN"}})
    payload = _make_fake_exe(b"MZ_DIALOG_INSTALL")
    rel = updater.ReleaseInfo(
        version="0.3.2",
        tag_name="v0.3.2",
        name="LanStack v0.3.2",
        notes="- 改进更新安装流程",
        published_at="",
        html_url="https://example.com/rel",
        asset_name="php-server.exe",
        asset_url="https://example.com/php-server.exe",
        asset_size=len(payload),
        sha256=_sha256(payload),
    )

    def fake_dl_update(release, progress=None, cancel=None):
        dest = updater.package_path_for(release)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload)
        return dest

    monkeypatch.setattr(updater, "download_update", fake_dl_update)
    monkeypatch.setattr(updater, "running_instances_of", lambda exe=None, **kw: [])
    monkeypatch.setattr(QMessageBox, "information", lambda *_a, **_kw: QMessageBox.StandardButton.Ok)

    dlg = UpdateDialog(rel, launch_detached=False)
    custom_dir = sandbox / "my_lanstack_install"
    dlg.dir_edit.setText(str(custom_dir))
    assert dlg.copy_config_check.isEnabled()
    assert dlg.copy_config_check.isChecked()

    loop = QEventLoop()
    dlg.accepted.connect(loop.quit)
    QTimer.singleShot(3000, loop.quit)
    dlg._start_install()
    if dlg.install_result is None:
        loop.exec()

    assert dlg.install_result is not None
    assert (custom_dir / "php-server.exe").read_bytes() == payload
    assert (custom_dir / "config" / "config.yaml").exists()
    assert updater.load_update_settings().install_dir == str(custom_dir)


def test_main_window_startup_check_respects_preference_and_status_bar(
    qapp, sandbox, fake_php, monkeypatch
):
    pytest.importorskip("PyQt6")
    from PyQt6.QtCore import QEventLoop, QTimer
    from PyQt6.QtWidgets import QMessageBox

    import core.nginx_manager as nm
    from core import updater
    from gui.main import MainWindow

    monkeypatch.setattr(nm.NginxManager, "running", lambda self: False)
    monkeypatch.setattr(nm.NginxManager, "version", lambda self: None)
    monkeypatch.setattr(nm.NginxManager, "installed", lambda self: False)

    calls = 0

    def fake_check():
        nonlocal calls
        calls += 1
        return updater.UpdateCheckResult(
            current_version=APP_VERSION,
            has_update=True,
            release=updater.ReleaseInfo(
                version="0.9.9",
                tag_name="v0.9.9",
                name="v0.9.9",
                notes="notes",
                published_at="",
                html_url="https://example.com/rel",
                asset_name="php-server.exe",
                asset_url="https://example.com/php-server.exe",
                asset_size=128,
            ),
            checked_at="2026-12-08 12:00:00",
        )

    monkeypatch.setattr(updater, "check_for_update", fake_check)
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_kw: QMessageBox.StandardButton.No)

    win = MainWindow()
    win._startup_update_timer.stop()

    # 关闭启动检查时，触发检查方法不应发网络请求
    updater.save_update_settings(check_on_startup=False)
    win._maybe_check_updates_on_startup()
    assert calls == 0

    # 开启启动检查且关闭自动下载时，发现新版后显示状态栏提醒但保持 found 状态
    updater.save_update_settings(check_on_startup=True, auto_download=False)
    loop = QEventLoop()
    win.settings_page.startup_update_found.connect(lambda _r: loop.quit())
    QTimer.singleShot(2000, loop.quit)
    win._maybe_check_updates_on_startup()
    if win.settings_page._update_state != "found":
        loop.exec()

    assert calls == 1
    assert win.settings_page._update_state == "found"
    assert not win._sb_update.isHidden()
    assert "0.9.9" in win._sb_update.text()
    win.close()


def test_launch_self_update_helper_avoids_detached_process(sandbox, monkeypatch):
    """回归：DETACHED_PROCESS 会让 PS -File 脚本静默不执行（退出码 0），
    helper 只能叠加 CREATE_NO_WINDOW，不允许再引入 DETACHED_PROCESS。"""
    import subprocess as _subprocess

    from core import updater

    if not hasattr(_subprocess, "CREATE_NO_WINDOW"):
        pytest.skip("非 Windows 平台没有控制台创建标志")

    captured: dict = {}

    class _FakePopen:
        def __init__(self, args, creationflags=0, **kwargs):
            captured["args"] = args
            captured["creationflags"] = creationflags
            captured["kwargs"] = kwargs

    monkeypatch.setattr(updater.subprocess, "Popen", _FakePopen)
    script = sandbox / "data" / "updates" / "apply_update_1.ps1"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("exit 0", encoding="utf-8-sig")

    updater.launch_self_update_helper(script)

    flags = captured["creationflags"]
    assert not flags & getattr(_subprocess, "DETACHED_PROCESS", 0x00000008)
    assert flags & getattr(_subprocess, "CREATE_NO_WINDOW", 0x08000000)
    assert captured["args"][:4] == ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass"]
    assert captured["args"][-2:] == ["-File", str(script)]


def test_relaunch_env_strips_pyinstaller_onefile_vars():
    """回归：自更新助手/重启的新进程必须剔除 PyInstaller onefile 的 _MEI 复用变量。

    这些变量让子进程直接复用旧 exe 的 _MEIxxxx 解压目录；旧进程退出后目录被删，
    重启的新 exe 就会弹窗 “Failed to load Python DLL ...\_MEIxxxx\python39.dll”。
    """
    from core import updater

    base = {
        "_PYI_APPLICATION_HOME_DIR": r"C:\Temp\_MEI00002a082",
        "_pyi_archive_file": r"C:\Temp\_MEI00002a082\php-server.pyz",
        "_PYI_PARENT_PROCESS_LEVEL": "1",
        "_PYI_SPLASH_IPC": "1234",
        "MEIPASS2": "keep-me",  # 不带下划线的普通变量不应被误删
        "_MEIPASS2": r"C:\Temp\_MEI_old",
        "PATH": r"C:\Windows",
        "LANGSTACK_KEEP": "1",
    }
    env = updater.relaunch_env(base)
    for key in (
        "_PYI_APPLICATION_HOME_DIR",
        "_pyi_archive_file",
        "_PYI_PARENT_PROCESS_LEVEL",
        "_PYI_SPLASH_IPC",
        "_MEIPASS2",
    ):
        assert key not in env
    assert env["MEIPASS2"] == "keep-me"
    assert env["PATH"] == r"C:\Windows"
    assert env["LANGSTACK_KEEP"] == "1"


def test_launch_helpers_pass_pyinstaller_clean_env(sandbox, monkeypatch):
    """自更新脚本与新版启动都必须显式传入剔除 PYI 变量后的 env。"""
    from core import updater

    monkeypatch.setenv("_PYI_APPLICATION_HOME_DIR", r"C:\Temp\_MEI00002a082")
    monkeypatch.setenv("_PYI_ARCHIVE_FILE", r"C:\Temp\_MEI00002a082\php-server.pyz")
    monkeypatch.setenv("_PYI_PARENT_PROCESS_LEVEL", "1")
    monkeypatch.setenv("LANGSTACK_KEEP", "1")

    captured: list[dict] = []

    class _FakePopen:
        def __init__(self, args, **kwargs):
            captured.append(kwargs)

    monkeypatch.setattr(updater.subprocess, "Popen", _FakePopen)
    script = sandbox / "apply_update.ps1"
    script.write_text("exit 0", encoding="utf-8-sig")

    updater.launch_self_update_helper(script)
    updater.launch_installed_app(sandbox / "app_home" / "php-server.exe")

    assert len(captured) == 2
    for kwargs in captured:
        env = kwargs.get("env")
        assert env is not None
        assert "_PYI_APPLICATION_HOME_DIR" not in env
        assert "_PYI_ARCHIVE_FILE" not in env
        assert "_PYI_PARENT_PROCESS_LEVEL" not in env
        assert env["LANGSTACK_KEEP"] == "1"


def test_self_update_script_clears_pyinstaller_env_before_relaunch(sandbox, monkeypatch):
    """生成的更新脚本自身也要清掉 _MEI 复用变量，然后再 Start-Process 新版。"""
    from core import updater

    target_dir = sandbox / "app_home"
    target_dir.mkdir(parents=True, exist_ok=True)
    stage_dir = sandbox / "data" / "updates" / "stage_y"
    stage_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(updater.sys, "frozen", True, raising=False)
    monkeypatch.setattr(updater.sys, "executable", str(target_dir / "php-server.exe"), raising=False)

    script = updater.prepare_self_update(
        stage_dir,
        target_dir,
        target_dir / "php-server.exe",
        relaunch=True,
        pid=123456,
        version="0.7.1",
    )
    ps_text = script.read_text(encoding="utf-8-sig")
    relaunch_idx = ps_text.find("Start-Process")
    assert relaunch_idx != -1
    for key in ("_PYI_APPLICATION_HOME_DIR", "_PYI_PARENT_PROCESS_LEVEL", "_MEIPASS2"):
        idx = ps_text.find(key)
        assert idx != -1 and idx < relaunch_idx, f"{key} 必须在 Start-Process 之前清理"


def test_prepare_self_update_script_gives_up_on_timeout(sandbox, monkeypatch):
    """主进程或同路径实例超时未退出时，脚本必须放弃安装并清理暂存目录，不得带锁强拷贝。"""
    import re as _re

    from core import updater

    target_dir = sandbox / "app_home"
    target_dir.mkdir(parents=True, exist_ok=True)
    stage_dir = sandbox / "data" / "updates" / "stage_x"
    stage_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(updater.sys, "frozen", True, raising=False)
    monkeypatch.setattr(updater.sys, "executable", str(target_dir / "php-server.exe"), raising=False)

    script = updater.prepare_self_update(
        stage_dir,
        target_dir,
        target_dir / "php-server.exe",
        relaunch=True,
        pid=123456,
        version="0.3.4",
    )
    ps_text = script.read_text(encoding="utf-8-sig")

    # 等待上限放宽（≥ 2.5 分钟），不与具体迭代数绑定
    m = _re.search(r"-lt (\d+)", ps_text)
    assert m and int(m.group(1)) >= 600
    # 等待条件包含同路径其它实例（MCP --mcp-http 进程也会锁 exe）
    assert "Win32_Process" in ps_text and "ExecutablePath" in ps_text
    # 超时放弃分支必须在 Copy-Item 之前，写结果文件并清理
    guard_idx = ps_text.find("if ($timedOut)")
    copy_idx = ps_text.find("Copy-Item")
    assert guard_idx != -1 and copy_idx != -1 and guard_idx < copy_idx
    timeout_block = ps_text[guard_idx:copy_idx]
    assert "exit 1" in timeout_block
    assert "Write-Result 'timeout'" in timeout_block
    assert "Remove-Staging" in timeout_block
    # 超时要区分原因：主窗口未关 vs 其它实例占用，两种提示都要有
    assert "Get-Process -Id $waitPid" in timeout_block
    assert "主窗口超过 5 分钟未关闭" in timeout_block
    assert "其它实例" in timeout_block
    # 拷贝失败也要写结果并清理，而不是裸 throw
    fail_idx = ps_text.find("Write-Result 'copy_failed'")
    assert fail_idx != -1 and fail_idx > copy_idx
    # 重启语句包在 try/catch 里，失败不影响清理
    relaunch_idx = ps_text.find("Start-Process")
    assert relaunch_idx != -1
    try_idx = ps_text.rfind("try {", 0, relaunch_idx)
    catch_idx = ps_text.find("} catch", relaunch_idx)
    assert try_idx != -1 and catch_idx != -1
    # 成功结果先于重启写入
    ok_idx = ps_text.find("Write-Result 'success'")
    assert ok_idx != -1 and ok_idx < relaunch_idx


def test_running_instances_of_filters_by_path_and_pids(sandbox, monkeypatch):
    """同路径才算实例；默认排除自身与引导进程，路径不同的同名进程不算。"""
    from core import updater

    exe = sandbox / "app_home" / "php-server.exe"
    fake = [
        {"pid": 100, "path": str(exe), "cmdline": "php-server.exe"},  # 自身
        {"pid": 200, "path": str(exe), "cmdline": "php-server.exe"},  # 引导进程
        {"pid": 300, "path": str(exe), "cmdline": "php-server.exe --mcp-http"},  # MCP 实例
        {"pid": 400, "path": "D:\\elsewhere\\php-server.exe", "cmdline": "php-server.exe"},  # 别的目录
        {"pid": 500, "path": "", "cmdline": "php-server.exe"},  # 无路径信息
    ]
    monkeypatch.setattr(updater, "_list_processes_by_name", lambda name: fake)
    # 默认排除「自身 + 父引导进程」：把当前 pid 家族伪装成 fake 里的 100/200
    monkeypatch.setattr(updater.os, "getpid", lambda: 100)
    monkeypatch.setattr(updater.os, "getppid", lambda: 200)

    others = updater.running_instances_of(exe, exclude_pid={100, 200})
    assert [i["pid"] for i in others] == [300]

    # 不传 exclude_pid 时默认排除自身与其父进程（打包 onefile 的 bootloader）
    others_default = updater.running_instances_of(exe)
    assert [i["pid"] for i in others_default] == [300]


def test_take_last_update_result_reads_and_clears(sandbox):
    """结果文件读一次即清除；坏 JSON 按无结果处理。"""
    import json as _json

    from core import updater

    assert updater.take_last_update_result() is None

    path = updater.update_result_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"status": "copy_failed", "version": "0.3.4", "detail": "boom"}
    path.write_text(_json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    assert updater.take_last_update_result() == payload
    assert not path.exists()
    assert updater.take_last_update_result() is None

    path.write_text("{not json", encoding="utf-8")
    assert updater.take_last_update_result() is None
    assert not path.exists()


def test_update_dialog_blocks_install_when_other_instances_running(
    qapp, sandbox, monkeypatch
):
    """安装前检测同路径其它实例（含 MCP --mcp-http）：存在则提示并取消安装。"""
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QMessageBox

    from core import updater
    from gui.update_dialog import UpdateDialog

    rel = updater.ReleaseInfo(
        version="0.9.9",
        tag_name="v0.9.9",
        name="LanStack v0.9.9",
        notes="",
        published_at="",
        html_url="https://example.com/rel",
        asset_name="php-server.exe",
        asset_url="https://example.com/php-server.exe",
        asset_size=10,
        sha256="",
    )
    monkeypatch.setattr(
        updater,
        "running_instances_of",
        lambda exe=None, **kw: [{"pid": 4321, "path": str(exe), "cmdline": "x"}],
    )
    warned: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *_a, **_kw: warned.append(_a[2]) or QMessageBox.StandardButton.Ok
    )
    monkeypatch.setattr(
        updater, "download_update", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("不应开始下载"))
    )

    dlg = UpdateDialog(rel, launch_detached=False)
    dlg._start_install()

    assert dlg._task is None  # 没有进入安装任务
    assert len(warned) == 1 and "4321" in warned[0]


def test_list_processes_by_name_forces_utf8_and_parses_chinese_paths(sandbox, monkeypatch):
    """回归：PS 5.1 在中文系统默认输出 GBK，中文路径会被解码成乱码导致检测不到实例。
    命令必须带 [Console]::OutputEncoding=UTF8 前缀，输出按 UTF-8 解码后中文路径可正确比对。"""
    from core import updater

    exe = sandbox / "中文安装目录" / "php-server.exe"
    captured: dict = {}

    class _FakeResult:
        stdout = f"300|{exe}|\"{exe}\" --mcp-http\n301|D:\\other\\php-server.exe|php-server.exe\n"
        stderr = ""

    def fake_run(args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return _FakeResult()

    monkeypatch.setattr(updater.subprocess, "run", fake_run)

    infos = updater._list_processes_by_name(exe.name)
    assert [i["pid"] for i in infos] == [300, 301]
    # 中文路径原样还原，没有被解成乱码
    assert "中文安装目录" in infos[0]["path"]
    # 命令前缀强制 UTF-8 输出，避免依赖系统区域设置
    cmd = captured["args"][-1]
    assert "[Console]::OutputEncoding" in cmd and "UTF8" in cmd
    assert captured["kwargs"]["encoding"] == "utf-8"

    # 端到端：中文路径下的实例能被识别（排除自身/引导进程后只剩 300）
    others = updater.running_instances_of(exe, exclude_pid={100, 200})
    assert [i["pid"] for i in others] == [300]


def test_main_window_reports_pending_update_result(qapp, sandbox, monkeypatch):
    """启动时读取上次自更新结果：失败仅用状态栏/托盘提示，不再弹模态弹窗。"""
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QMessageBox

    import core.nginx_manager as nm
    from core import updater
    from gui.main import MainWindow

    monkeypatch.setattr(nm.NginxManager, "running", lambda self: False)
    monkeypatch.setattr(nm.NginxManager, "version", lambda self: None)
    monkeypatch.setattr(nm.NginxManager, "installed", lambda self: False)
    monkeypatch.setattr(
        updater,
        "take_last_update_result",
        lambda: {"status": "copy_failed", "version": "0.3.4", "detail": "boom"},
    )
    warned: list = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *_a, **_kw: warned.append(_a) or QMessageBox.StandardButton.Ok,
    )
    updater.save_update_settings(check_on_startup=False)

    win = MainWindow()
    win._on_startup_update_timer()
    message = win.statusBar().currentMessage()
    win._quitting = True
    win.close()

    assert warned == []
    assert "0.3.4" in message and "boom" in message

