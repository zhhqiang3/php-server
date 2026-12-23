"""FastCGI 端口修改：端口校验、站点配置同步、服务重启与失败回滚。"""

from __future__ import annotations

import pytest

from core.paths import load_config


class FakePopen:
    """模拟 subprocess.Popen：记录启动参数与结束状态，不真的起进程。"""

    instances: list["FakePopen"] = []

    def __init__(self, args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.pid = 2000 + len(FakePopen.instances)
        self.returncode = None
        self.terminated = False
        FakePopen.instances.append(self)

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 0

    def kill(self):
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode


class FakeNginx:
    def __init__(self, *, installed=True, running=True, fail=False):
        self._installed = installed
        self._running = running
        self._fail = fail
        self.reloads = 0

    def installed(self):
        return self._installed

    def running(self):
        return self._running

    def reload(self):
        self.reloads += 1
        if self._fail:
            raise RuntimeError("nginx 配置校验失败")


@pytest.fixture()
def mgr(sandbox, fake_php, monkeypatch):
    import core.cgi_manager as cm

    FakePopen.instances = []
    monkeypatch.setattr(cm.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(cm.CgiManager, "_wait_for_ready", lambda self, *a, **kw: None)
    return cm.CgiManager()


def _add_site(mgr, sandbox, name="s1", version="8.3.36", port=8080):
    return mgr.sites.add(name, f"{name}.local", port, str(sandbox / f"w_{name}"), version)


# ---------- 端口可用性判定 ----------

def test_default_ports_stay_in_configured_range(sandbox):
    import core.php_manager as pm

    assert pm.CGI_PORT_MIN == 32100 and pm.CGI_PORT_MAX == 33000
    for version in ("7.4.33", "8.0.30", "8.3.36", "8.4.27", "9.9.99", "100.0.1"):
        assert pm.CGI_PORT_MIN <= pm._default_cgi_port(version) < pm.CGI_PORT_MAX
    assert pm._default_cgi_port("8.3.36") == 32903
    assert pm._default_cgi_port("8.4.27") == 32904
    assert pm._default_cgi_port("7.4.33") == 32804
    assert pm._default_cgi_port("not-a-version") == pm.CGI_PORT_MIN


def test_find_free_port_wraps_within_range(sandbox, monkeypatch):
    import core.php_manager as pm

    monkeypatch.setattr(pm, "excluded_port_ranges", lambda refresh=False: [])
    monkeypatch.setattr(
        pm, "is_port_bindable", lambda port, host="127.0.0.1": port < 32999
    )
    assert pm.find_free_cgi_port(32999) == pm.CGI_PORT_MIN


def test_find_free_port_skips_excluded_and_unbindable(sandbox, monkeypatch):
    import core.php_manager as pm

    monkeypatch.setattr(pm, "excluded_port_ranges", lambda refresh=False: [(32903, 32910)])
    monkeypatch.setattr(pm, "is_port_bindable", lambda port, host="127.0.0.1": port != 32912)
    assert pm.find_free_cgi_port(32903, used={32911}) == 32913


def test_is_port_bindable_detects_occupied_port():
    import socket

    import core.php_manager as pm

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        assert pm.is_port_bindable(port) is False


def test_set_cgi_port_validates_and_persists(sandbox, fake_php, monkeypatch):
    import core.php_manager as pm

    php = pm.PHPManager()
    assert php.cgi_port("8.3.36") == 32903
    assert php.set_cgi_port("8.3.36", 32980) == 32980
    assert load_config()["php"]["cgi_ports"]["8.3.36"] == 32980

    php.set_cgi_port("8.4.27", 32904)
    with pytest.raises(ValueError, match="已被 PHP"):
        php.set_cgi_port("8.3.36", 32904)
    monkeypatch.setattr(pm, "excluded_port_ranges", lambda refresh=False: [(32990, 32995)])
    with pytest.raises(ValueError, match="排除端口"):
        php.set_cgi_port("8.3.36", 32990)
    monkeypatch.setattr(pm, "is_port_bindable", lambda port, host="127.0.0.1": False)
    with pytest.raises(ValueError, match="无法绑定"):
        php.set_cgi_port("8.3.36", 32960)
    assert load_config()["php"]["cgi_ports"]["8.3.36"] == 32980


def test_manual_port_may_be_outside_default_range(sandbox, fake_php):
    from core.php_manager import PHPManager

    php = PHPManager()
    assert php.set_cgi_port("8.3.36", 39803) == 39803
    assert load_config()["php"]["cgi_ports"]["8.3.36"] == 39803


# ---------- 站点片段同步 ----------

def test_rebind_fastcgi_port_preserves_hand_edit(sandbox, fake_php, mgr):
    site = _add_site(mgr, sandbox)
    assert "fastcgi_pass 127.0.0.1:32903" in mgr.sites.read_conf(site["name"])
    original = mgr.sites.read_conf(site["name"]).replace(
        "    location / {", "    # 手改过的片段要保留\n    location / {"
    )
    mgr.sites.write_conf(site["name"], original)

    assert mgr.sites.rebind_fastcgi_port(32903, 32980, "8.3.36") == ["s1"]
    patched = mgr.sites.read_conf("s1")
    assert "fastcgi_pass 127.0.0.1:32980;" in patched
    assert "# 手改过的片段要保留" in patched


def test_rebind_fastcgi_port_updates_explicit_cgi_port(sandbox, fake_php, mgr):
    _add_site(mgr, sandbox)
    site = mgr.sites.get("s1")
    site["cgi_port"] = 32903
    mgr.sites._save_meta("s1", site)

    assert mgr.sites.rebind_fastcgi_port(32903, 32980, "8.3.36") == ["s1"]
    assert mgr.sites.get("s1")["cgi_port"] == 32980
    assert "fastcgi_pass 127.0.0.1:32980;" in mgr.sites.read_conf("s1")


def test_rebind_fastcgi_port_skips_other_versions(sandbox, fake_php, mgr):
    _add_site(mgr, sandbox, "a")
    _add_site(mgr, sandbox, "b", "8.4.27", 8081)
    assert mgr.sites.rebind_fastcgi_port(32903, 32980, "8.3.36") == ["a"]
    assert "fastcgi_pass 127.0.0.1:32904;" in mgr.sites.read_conf("b")
    assert "fastcgi_pass 127.0.0.1:32980;" in mgr.sites.read_conf("a")


# ---------- 换端口编排 ----------

def test_change_port_syncs_config_sites_and_services(sandbox, fake_php, mgr):
    site = _add_site(mgr, sandbox)
    mgr.start_site(site)
    old_proc = FakePopen.instances[0]
    nginx = FakeNginx()

    result = mgr.change_port("8.3.36", 32980, nginx=nginx)

    assert result["version"] == "8.3.36"
    assert (result["old_port"], result["new_port"]) == (32903, 32980)
    assert result["sites"] == ["s1"]
    assert result["reloaded"] is True
    assert load_config()["php"]["cgi_ports"]["8.3.36"] == 32980
    assert "fastcgi_pass 127.0.0.1:32980;" in mgr.sites.read_conf("s1")
    assert old_proc.terminated, "旧端口的 php-cgi 必须停掉"
    assert nginx.reloads == 1
    assert mgr.running_ports() == [("8.3.36", 32980)]
    assert FakePopen.instances[-1].args[-1] == "127.0.0.1:32980"


def test_change_port_auto_avoid_excluded_range(sandbox, fake_php, mgr, monkeypatch):
    import core.php_manager as pm

    _add_site(mgr, sandbox)
    monkeypatch.setattr(pm, "excluded_port_ranges", lambda refresh=False: [(32903, 32973)])
    result = mgr.change_port("8.3.36", None, nginx=FakeNginx(installed=False), restart=False)
    assert result["new_port"] == 32974
    assert "fastcgi_pass 127.0.0.1:32974;" in mgr.sites.read_conf("s1")


def test_change_port_rejects_excluded_port_without_side_effects(sandbox, fake_php, mgr, monkeypatch):
    import core.php_manager as pm

    _add_site(mgr, sandbox)
    before = mgr.sites.read_conf("s1")
    monkeypatch.setattr(pm, "excluded_port_ranges", lambda refresh=False: [(32980, 32990)])
    with pytest.raises(ValueError, match="排除端口"):
        mgr.change_port("8.3.36", 32980, nginx=FakeNginx(installed=False))
    assert load_config()["php"]["cgi_ports"]["8.3.36"] == 32903
    assert mgr.sites.read_conf("s1") == before


def test_change_port_rolls_back_on_nginx_failure(sandbox, fake_php, mgr):
    _add_site(mgr, sandbox)
    before = mgr.sites.read_conf("s1")
    with pytest.raises(RuntimeError, match="nginx"):
        mgr.change_port("8.3.36", 32980, nginx=FakeNginx(fail=True))
    assert load_config()["php"]["cgi_ports"]["8.3.36"] == 32903
    assert mgr.sites.read_conf("s1") == before


def test_sync_all_heals_excluded_port(sandbox, fake_php, mgr, monkeypatch):
    import core.cgi_manager as cm
    import core.php_manager as pm

    _add_site(mgr, sandbox)
    monkeypatch.setattr(pm, "excluded_port_ranges", lambda refresh=False: [(32903, 32910)])
    monkeypatch.setattr(cm, "port_listening", lambda port, host="127.0.0.1", timeout=0.25: False)
    started = mgr.sync_all()
    assert started == [("8.3.36", 32911)]
    assert load_config()["php"]["cgi_ports"]["8.3.36"] == 32911
    assert "fastcgi_pass 127.0.0.1:32911;" in mgr.sites.read_conf("s1")


# ---------- GUI ----------

def test_php_page_change_port_emits_signal(qapp, sandbox, fake_php, monkeypatch):
    pytest.importorskip("PyQt6")
    from gui.php_page import PhpPage

    page = PhpPage()
    page.refresh()
    version = page.list.item(page.list.currentRow(), 0).text()
    assert page.port_edit.text() == "32904"  # 列表按版本倒序，默认选中 8.4.27

    applied = []

    class StubCgi:
        def change_port(self, version, port):
            applied.append((version, port))
            from core.php_manager import PHPManager

            PHPManager().set_cgi_port(version, port)
            return {
                "version": version,
                "old_port": 32904,
                "new_port": port,
                "sites": [],
                "reloaded": False,
                "restarted": [],
            }

    monkeypatch.setattr(page, "_cgi_manager", lambda: StubCgi())
    emitted = []
    page.port_changed.connect(lambda v, p: emitted.append((v, p)))
    page.port_edit.setText("32980")
    page.change_port()

    assert applied == [(version, 32980)]
    assert emitted == [(version, 32980)]
    assert page.port_edit.text() == "32980"
