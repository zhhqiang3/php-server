"""服务鲁棒性测试：PHP-CGI 验活与日志、Nginx 配置回滚与无 PIPE 启动、Watchdog 退避与熔断。"""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest


def test_cgi_wait_for_ready_reports_log_on_instant_exit(sandbox, fake_php):
    import core.cgi_manager as cm

    mgr = cm.CgiManager()
    log = mgr.log_path("8.3.36", 32903)
    log.write_text("Address already in use", encoding="utf-8")

    proc = SimpleNamespace(poll=lambda: 1)
    with pytest.raises(RuntimeError, match="Address already in use"):
        mgr._wait_for_ready(proc, "8.3.36", 32903, log, timeout=0.2)


def test_nginx_start_does_not_use_pipes(sandbox, monkeypatch):
    import core.nginx_manager as nm

    mgr = nm.NginxManager()
    mgr.prefix.mkdir(parents=True, exist_ok=True)
    exe = mgr.prefix / "nginx.exe"
    exe.write_bytes(b"")

    captured: dict = {}

    class DummyProc:
        returncode = None

        def poll(self):
            return None

    def fake_popen(args, **kwargs):
        captured["kwargs"] = kwargs
        return DummyProc()

    monkeypatch.setattr(nm.subprocess, "Popen", fake_popen)
    checks = iter([False, True])
    monkeypatch.setattr(mgr, "running", lambda: next(checks, True))

    mgr.start()
    assert captured["kwargs"]["stdout"] != subprocess.PIPE
    assert captured["kwargs"]["stderr"] != subprocess.PIPE


def test_nginx_reload_rolls_back_on_invalid_config(sandbox, monkeypatch):
    import core.nginx_manager as nm

    mgr = nm.NginxManager()
    conf_dir = mgr.prefix / "conf"
    conf_dir.mkdir(parents=True, exist_ok=True)
    exe = mgr.prefix / "nginx.exe"
    exe.write_bytes(b"")
    conf_path = conf_dir / "nginx.conf"
    conf_path.write_text("# old good config\n", encoding="utf-8")

    def fake_write():
        conf_path.write_text("# broken config\n", encoding="utf-8")
        return conf_path

    monkeypatch.setattr(mgr.sites, "write_nginx_conf", fake_write)
    monkeypatch.setattr(mgr, "running", lambda: True)
    monkeypatch.setattr(
        mgr,
        "_run",
        lambda args, check=False: subprocess.CompletedProcess(
            args, 1, stdout="", stderr="nginx: configuration file test failed"
        ),
    )

    with pytest.raises(RuntimeError, match="已回滚"):
        mgr.reload()
    assert conf_path.read_text(encoding="utf-8") == "# old good config\n"


def test_watchdog_backoff_circuit_breaker_and_recovery(sandbox, fake_php):
    from core.service_watchdog import ServiceWatchdog
    from core.site_manager import SiteManager

    sites = SiteManager()
    sites.add("s1", "a.local", 8080, str(sandbox / "w1"), "8.3.36")

    class FakeNginx:
        def __init__(self):
            self.up = False
            self.fail = True
            self.starts = 0

        def installed(self):
            return True

        def running(self):
            return self.up

        def start(self):
            self.starts += 1
            if self.fail:
                raise RuntimeError("boom")
            self.up = True

    class FakeCgi:
        def __init__(self):
            from core.php_manager import PHPManager

            self.php = PHPManager()
            self.sites = sites
            self.up = True

        def is_healthy(self, port):
            return self.up

        def cleanup_port(self, port):
            return []

        def start(self, version, port):
            self.up = True

    nginx = FakeNginx()
    cgi = FakeCgi()
    wd = ServiceWatchdog(nginx, cgi, backoff=(2.0, 5.0), max_failures=3)

    # 未设为期望运行时不主动拉起
    assert wd.check_once(now=0.0) == []
    assert nginx.starts == 0

    # 开启守护后按退避重试，第 3 次熔断
    wd.set_desired_running(True)
    e1 = wd.check_once(now=0.0)
    assert len(e1) == 1 and e1[0].level == "WARN" and nginx.starts == 1
    assert wd.check_once(now=1.0) == []  # 退避期 2s 内不重试
    e2 = wd.check_once(now=2.0)
    assert len(e2) == 1 and e2[0].level == "WARN" and nginx.starts == 2
    assert wd.check_once(now=6.0) == []  # 退避期 5s 内不重试
    e3 = wd.check_once(now=7.0)
    assert len(e3) == 1 and e3[0].tripped is True and nginx.starts == 3
    assert wd.check_once(now=999.0) == []  # 已熔断，不再重启

    # 手动重置后可恢复拉起
    nginx.fail = False
    wd.reset()
    e4 = wd.check_once(now=1000.0)
    assert len(e4) == 1 and e4[0].level == "SUCCESS" and nginx.up is True
