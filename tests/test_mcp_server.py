"""MCP Server：协议层（JSON-RPC over stdio）与工具层（复用 core 管理器）测试。"""

from __future__ import annotations

import io
import json

import pytest

from core.mcp_server import LanStackMcpServer, serve


def _req(msg_id, method: str, params: dict | None = None) -> dict:
    message = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        message["params"] = params
    return message


def test_initialize_returns_capabilities_and_server_info():
    server = LanStackMcpServer()
    resp = server.handle(_req(1, "initialize", {"protocolVersion": "2024-11-05"}))
    result = resp["result"]
    assert result["serverInfo"]["name"] == "lanstack"
    assert result["protocolVersion"] == "2024-11-05"
    assert "tools" in result["capabilities"]


def test_tools_list_schema():
    server = LanStackMcpServer()
    tools = server.handle(_req(2, "tools/list"))["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {
        "lanstack_status",
        "lanstack_list_sites",
        "lanstack_add_site",
        "lanstack_update_site",
        "lanstack_remove_site",
        "lanstack_nginx",
        "lanstack_list_php",
        "lanstack_switch_php",
        "lanstack_set_extensions",
        "lanstack_read_log",
    } <= names
    for tool in tools:
        assert tool["inputSchema"]["type"] == "object"
        assert tool["description"]


def test_notification_and_ping():
    server = LanStackMcpServer()
    assert server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert server.handle(_req(3, "ping"))["result"] == {}


def test_unknown_method_is_jsonrpc_error():
    server = LanStackMcpServer()
    resp = server.handle(_req(4, "no/such/method"))
    assert resp["error"]["code"] == -32601


def test_unknown_tool_returns_is_error():
    server = LanStackMcpServer()
    resp = server.handle(_req(5, "tools/call", {"name": "nope", "arguments": {}}))
    assert resp["result"]["isError"] is True


def test_status_tool_reads_sandbox(sandbox, fake_php):
    server = LanStackMcpServer()
    resp = server.handle(_req(6, "tools/call", {"name": "lanstack_status", "arguments": {}}))
    result = resp["result"]
    assert result["isError"] is False
    payload = json.loads(result["content"][0]["text"])
    assert sorted(payload["php_installed"]) == ["8.3.36", "8.4.27"]


def test_site_roundtrip_via_tools(sandbox, fake_php, monkeypatch):
    """add -> list -> read_conf 全链路；hosts 用 127.0.0.1 避免碰真实 hosts。"""
    import core.nginx_manager as nm

    monkeypatch.setattr(nm.NginxManager, "running", lambda self: False)

    server = LanStackMcpServer()
    resp = server.handle(
        _req(
            7,
            "tools/call",
            {
                "name": "lanstack_add_site",
                "arguments": {
                    "name": "demo",
                    "host": "127.0.0.1",
                    "port": 8090,
                    "root": str(sandbox / "www" / "demo"),
                    "php_version": "8.3.36",
                },
            },
        )
    )
    assert resp["result"]["isError"] is False, resp["result"]["content"][0]["text"]

    sites = json.loads(
        server.handle(_req(8, "tools/call", {"name": "lanstack_list_sites", "arguments": {}}))
        ["result"]["content"][0]["text"]
    )
    assert [(s["name"], s["port"]) for s in sites] == [("demo", 8090)]

    conf = server.handle(
        _req(9, "tools/call", {"name": "lanstack_get_site_conf", "arguments": {"name": "demo"}})
    )["result"]["content"][0]["text"]
    assert "listen 8090" in conf and "server_name 127.0.0.1" in conf


def test_switch_php_and_extension_tools(sandbox, fake_php):
    server = LanStackMcpServer()
    resp = server.handle(
        _req(10, "tools/call", {"name": "lanstack_switch_php", "arguments": {"version": "8.4.27"}})
    )
    assert resp["result"]["isError"] is False
    assert "8.4.27" in resp["result"]["content"][0]["text"]

    states = json.loads(
        server.handle(
            _req(11, "tools/call", {"name": "lanstack_list_extensions", "arguments": {"version": "8.4.27"}})
        )["result"]["content"][0]["text"]
    )
    assert isinstance(states, dict) and states

    resp = server.handle(
        _req(
            12,
            "tools/call",
            {"name": "lanstack_set_extensions", "arguments": {"version": "8.4.27", "extensions": {"curl": True}, "restart_cgi": False}},
        )
    )
    assert resp["result"]["isError"] is False

    states = json.loads(
        server.handle(
            _req(13, "tools/call", {"name": "lanstack_list_extensions", "arguments": {"version": "8.4.27"}})
        )["result"]["content"][0]["text"]
    )
    assert states["curl"] is True


def test_serve_stdio_roundtrip(sandbox, fake_php, monkeypatch, capsys):
    """整条 stdio 链路：initialize + tools/list 逐行进出。"""
    lines = [
        json.dumps(_req(1, "initialize", {"protocolVersion": "2024-11-05"}), ensure_ascii=False),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps(_req(2, "tools/list")),
    ]
    monkeypatch.setattr("core.mcp_server.sys.stdin", io.StringIO("\n".join(lines) + "\n"))
    serve()
    out_lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert len(out_lines) == 2  # 通知不回包
    first = json.loads(out_lines[0])
    second = json.loads(out_lines[1])
    assert first["id"] == 1 and first["result"]["serverInfo"]["name"] == "lanstack"
    assert second["id"] == 2 and second["result"]["tools"]


def test_mcp_flag_runs_server_mode(sandbox, fake_php, monkeypatch, capsys):
    """python -m gui.main --mcp 应进入 MCP Server 而不是弹 GUI。"""
    from gui import main as gui_main

    lines = [json.dumps(_req(1, "tools/list"))]
    monkeypatch.setattr("core.mcp_server.sys.stdin", io.StringIO("\n".join(lines) + "\n"))
    monkeypatch.setattr("sys.argv", ["lanstack", "--mcp"])

    gui_main.main()  # 走 --mcp 分支 serve() 后返回，不构建 QApplication

    out = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert json.loads(out[0])["result"]["tools"]


def test_update_site_regenerates_conf_and_syncs_hosts(sandbox, fake_php, monkeypatch):
    """update_site 必须同步重建 site.conf，并在域名变更时维护 .local hosts。"""
    import core.hosts_manager as hm
    import core.nginx_manager as nm

    monkeypatch.setattr(nm.NginxManager, "running", lambda self: False)
    hosts_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(hm.HostsManager, "ensure", lambda self, ip, host: hosts_calls.append(("ensure", host)) or True)
    monkeypatch.setattr(hm.HostsManager, "remove", lambda self, host: hosts_calls.append(("remove", host)))

    server = LanStackMcpServer()
    server.handle(
        _req(
            20,
            "tools/call",
            {
                "name": "lanstack_add_site",
                "arguments": {
                    "name": "app",
                    "host": "old.local",
                    "port": 8080,
                    "root": str(sandbox / "www" / "app1"),
                    "php_version": "8.3.36",
                },
            },
        )
    )
    resp = server.handle(
        _req(
            21,
            "tools/call",
            {
                "name": "lanstack_update_site",
                "arguments": {
                    "name": "app",
                    "host": "new.local",
                    "port": 8088,
                    "php_version": "8.4.27",
                },
            },
        )
    )
    assert resp["result"]["isError"] is False, resp["result"]["content"][0]["text"]

    conf = server.handle(
        _req(22, "tools/call", {"name": "lanstack_get_site_conf", "arguments": {"name": "app"}})
    )["result"]["content"][0]["text"]
    assert "listen 8088;" in conf
    assert "server_name new.local;" in conf
    assert "127.0.0.1:32904;" in conf
    assert ("ensure", "old.local") in hosts_calls
    assert ("ensure", "new.local") in hosts_calls
    assert ("remove", "old.local") in hosts_calls


def test_remove_site_keeps_shared_local_host(sandbox, fake_php, monkeypatch):
    import core.hosts_manager as hm
    import core.nginx_manager as nm

    monkeypatch.setattr(nm.NginxManager, "running", lambda self: False)
    removed: list[str] = []
    monkeypatch.setattr(hm.HostsManager, "ensure", lambda self, ip, host: True)
    monkeypatch.setattr(hm.HostsManager, "remove", lambda self, host: removed.append(host))

    server = LanStackMcpServer()
    for idx, port in enumerate((8081, 8082), start=1):
        add_resp = server.handle(
            _req(
                30 + idx,
                "tools/call",
                {
                    "name": "lanstack_add_site",
                    "arguments": {
                        "name": f"s{idx}",
                        "host": "shared.local",
                        "port": port,
                        "root": str(sandbox / "www" / f"s{idx}"),
                        "php_version": "8.3.36",
                    },
                },
            )
        )
        assert add_resp["result"]["isError"] is False

    server.handle(_req(33, "tools/call", {"name": "lanstack_remove_site", "arguments": {"name": "s1"}}))
    assert removed == []

    server.handle(_req(34, "tools/call", {"name": "lanstack_remove_site", "arguments": {"name": "s2"}}))
    assert removed == ["shared.local"]


def test_write_site_conf_rolls_back_on_invalid_nginx_syntax(sandbox, fake_php, monkeypatch):
    import core.nginx_manager as nm

    monkeypatch.setattr(nm.NginxManager, "running", lambda self: False)
    monkeypatch.setattr(nm.NginxManager, "installed", lambda self: True)

    def fail_test_config(self):
        raise RuntimeError("nginx: [emerg] unexpected end of file")

    monkeypatch.setattr(nm.NginxManager, "test_config", fail_test_config)

    server = LanStackMcpServer()
    add_resp = server.handle(
        _req(
            40,
            "tools/call",
            {
                "name": "lanstack_add_site",
                "arguments": {
                    "name": "demo",
                    "host": "127.0.0.1",
                    "port": 8091,
                    "root": str(sandbox / "www" / "demo"),
                    "php_version": "8.3.36",
                },
            },
        )
    )
    assert add_resp["result"]["isError"] is False
    original_conf = server.handle(
        _req(41, "tools/call", {"name": "lanstack_get_site_conf", "arguments": {"name": "demo"}})
    )["result"]["content"][0]["text"]

    resp = server.handle(
        _req(
            42,
            "tools/call",
            {"name": "lanstack_write_site_conf", "arguments": {"name": "demo", "content": "broken {"}},
        )
    )
    assert resp["result"]["isError"] is True
    assert "unexpected end" in resp["result"]["content"][0]["text"]

    after_conf = server.handle(
        _req(43, "tools/call", {"name": "lanstack_get_site_conf", "arguments": {"name": "demo"}})
    )["result"]["content"][0]["text"]
    assert after_conf == original_conf


def test_discover_external_php_cgi_ports(sandbox, fake_php, monkeypatch):
    """status / list_php 应能识别由 GUI 等外部进程拉起的 php-cgi。"""
    import core.cgi_manager as cm

    cgi_exe = (fake_php["8.3.36"] / "php-cgi.exe").resolve()
    monkeypatch.setattr(
        cm,
        "_list_php_cgi",
        lambda: [(4321, f'"{cgi_exe}" -b 127.0.0.1:32903')],
    )

    server = LanStackMcpServer()
    status = json.loads(
        server.handle(_req(50, "tools/call", {"name": "lanstack_status", "arguments": {}}))
        ["result"]["content"][0]["text"]
    )
    assert status["php_cgi_ports"] == {"8.3.36": 32903}

    php_rows = json.loads(
        server.handle(_req(51, "tools/call", {"name": "lanstack_list_php", "arguments": {}}))
        ["result"]["content"][0]["text"]
    )
    by_ver = {row["version"]: row for row in php_rows}
    assert by_ver["8.3.36"]["fastcgi_port"] == ":32903"
    assert "未运行" in by_ver["8.4.27"]["fastcgi_port"]


def test_nginx_tool_and_invalid_php_version_and_stdio_guards(sandbox, fake_php, monkeypatch, capsys):
    import core.nginx_manager as nm

    actions: list[str] = []
    monkeypatch.setattr(nm.NginxManager, "start", lambda self: actions.append("start"))
    monkeypatch.setattr(nm.NginxManager, "stop", lambda self: actions.append("stop"))
    monkeypatch.setattr(nm.NginxManager, "reload", lambda self: actions.append("reload"))
    monkeypatch.setattr(nm.NginxManager, "test_config", lambda self: "syntax is ok")

    server = LanStackMcpServer()
    for act in ("test", "start", "reload", "stop"):
        r = server.handle(_req(60, "tools/call", {"name": "lanstack_nginx", "arguments": {"action": act}}))
        assert r["result"]["isError"] is False
    assert actions == ["start", "reload", "stop"]

    bad_site = server.handle(
        _req(
            61,
            "tools/call",
            {
                "name": "lanstack_add_site",
                "arguments": {
                    "name": "bad",
                    "host": "127.0.0.1",
                    "port": 8099,
                    "root": str(sandbox / "www" / "bad"),
                    "php_version": "9.9.9",
                },
            },
        )
    )
    assert bad_site["result"]["isError"] is True
    assert "9.9.9" in bad_site["result"]["content"][0]["text"]

    # 无 stdin 时直接安全返回；坏 JSON 返回 -32700
    monkeypatch.setattr("core.mcp_server.sys.stdin", None)
    serve()
    monkeypatch.setattr("core.mcp_server.sys.stdin", io.StringIO("{not json\n"))
    serve()
    err_resp = json.loads(capsys.readouterr().out.strip())
    assert err_resp["error"]["code"] == -32700


def test_settings_page_mcp_card_formatting_and_i18n(qapp, sandbox, monkeypatch):
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication

    from gui.settings_page import SettingsPage

    monkeypatch.setattr(
        SettingsPage,
        "_mcp_command_args",
        lambda self: (r"C:\Program Files\Python39\python.exe", [r"D:\my app\core\mcp_server.py"]),
    )
    page = SettingsPage()

    # 输入框为单行紧凑 JSON；复制为带缩进的多行 JSON
    assert "\n" not in page._mcp_config_edit.text()
    assert json.loads(page._mcp_config_edit.text())["mcpServers"]["lanstack"]["command"].endswith("python.exe")

    page._mcp_copy_json_btn.click()
    copied_json = QApplication.clipboard().text()
    assert "\n" in copied_json
    assert json.loads(copied_json)["mcpServers"]["lanstack"]["args"] == [r"D:\my app\core\mcp_server.py"]

    # 含空格路径在 CLI 命令中必须带引号
    page._mcp_copy_cli_btn.click()
    copied_cli = QApplication.clipboard().text()
    assert '"C:\\Program Files\\Python39\\python.exe"' in copied_cli
    assert '"D:\\my app\\core\\mcp_server.py"' in copied_cli

    # cli_hint 文案展示且随语言切换更新
    assert "命令行注册：" in page._mcp_cli_hint.text()
    page.retranslate("en")
    assert "CLI registration:" in page._mcp_cli_hint.text()
    page.shutdown_workers()


def test_hosts_permission_error_does_not_abort_site_tools(sandbox, fake_php, monkeypatch):
    """无管理员权限写 hosts 时，建站/改站/删站不应失败，应返回警告提示并继续重载。"""
    import core.hosts_manager as hm
    import core.nginx_manager as nm

    reloaded = []
    monkeypatch.setattr(nm.NginxManager, "running", lambda self: True)
    monkeypatch.setattr(nm.NginxManager, "reload", lambda self: reloaded.append("reload"))

    def deny(*_a, **_kw):
        raise PermissionError("Access is denied")

    monkeypatch.setattr(hm.HostsManager, "ensure", deny)
    monkeypatch.setattr(hm.HostsManager, "remove", deny)

    server = LanStackMcpServer()
    monkeypatch.setattr(server, "_sync_cgi", lambda: [("8.3.36", 32903)])
    add_r = server.handle(
        _req(
            70,
            "tools/call",
            {
                "name": "lanstack_add_site",
                "arguments": {
                    "name": "noperm",
                    "host": "noperm.local",
                    "port": 8085,
                    "root": str(sandbox / "www" / "noperm"),
                    "php_version": "8.3.36",
                },
            },
        )
    )
    assert add_r["result"]["isError"] is False
    text = add_r["result"]["content"][0]["text"]
    assert "无权限写入系统 hosts" in text
    assert "Nginx 配置已重载" in text
    assert reloaded == ["reload"]

    rm_r = server.handle(_req(71, "tools/call", {"name": "lanstack_remove_site", "arguments": {"name": "noperm"}}))
    assert rm_r["result"]["isError"] is False
    assert "无权限清理系统 hosts" in rm_r["result"]["content"][0]["text"]


def test_php_ini_tools_php_error_log_and_resources(sandbox, fake_php, monkeypatch):
    """验证 php.ini 读写工具、php-error 日志读取与 MCP Resources (list/read)。"""
    import core.nginx_manager as nm

    monkeypatch.setattr(nm.NginxManager, "running", lambda self: False)

    server = LanStackMcpServer()
    init_res = server.handle(_req(80, "initialize", {"protocolVersion": "2024-11-05"}))["result"]
    assert "resources" in init_res["capabilities"]

    # 读 php.ini 指定键与原文
    get_res = server.handle(
        _req(
            81,
            "tools/call",
            {"name": "lanstack_get_php_ini", "arguments": {"version": "8.3.36", "keys": ["memory_limit"]}},
        )
    )
    assert get_res["result"]["isError"] is False
    data = json.loads(get_res["result"]["content"][0]["text"])
    assert data["values"]["memory_limit"] == "128M"

    # 写 php.ini（带错误日志路径）
    err_log = sandbox / "php_errors.log"
    err_log.write_text("line1\nPHP Warning: test error\n", encoding="utf-8")
    set_res = server.handle(
        _req(
            82,
            "tools/call",
            {
                "name": "lanstack_set_php_ini",
                "arguments": {
                    "version": "8.3.36",
                    "values": {"memory_limit": "512M", "error_log": str(err_log)},
                    "restart_cgi": False,
                },
            },
        )
    )
    assert set_res["result"]["isError"] is False

    # 读取更新后的值 & php-error 日志
    get_after = json.loads(
        server.handle(
            _req(
                83,
                "tools/call",
                {"name": "lanstack_get_php_ini", "arguments": {"version": "8.3.36", "keys": ["memory_limit"]}},
            )
        )["result"]["content"][0]["text"]
    )
    assert get_after["values"]["memory_limit"] == "512M"

    log_res = server.handle(
        _req(
            84,
            "tools/call",
            {"name": "lanstack_read_log", "arguments": {"kind": "php-error", "version": "8.3.36", "lines": 10}},
        )
    )
    assert log_res["result"]["isError"] is False
    assert "PHP Warning: test error" in log_res["result"]["content"][0]["text"]

    # Resources list + read
    server.handle(
        _req(
            85,
            "tools/call",
            {
                "name": "lanstack_add_site",
                "arguments": {
                    "name": "resdemo",
                    "host": "127.0.0.1",
                    "port": 8095,
                    "root": str(sandbox / "www" / "resdemo"),
                    "php_version": "8.3.36",
                },
            },
        )
    )
    resources = server.handle(_req(86, "resources/list"))["result"]["resources"]
    uris = {r["uri"] for r in resources}
    assert {
        "lanstack://status",
        "lanstack://sites",
        "lanstack://hosts",
        "lanstack://site/resdemo/conf",
        "lanstack://php/8.3.36/ini",
    } <= uris

    read_conf = server.handle(_req(87, "resources/read", {"uri": "lanstack://site/resdemo/conf"}))["result"]
    assert "listen 8095" in read_conf["contents"][0]["text"]
    read_ini = server.handle(_req(88, "resources/read", {"uri": "lanstack://php/8.3.36/ini"}))["result"]
    assert "memory_limit = 512M" in read_ini["contents"][0]["text"]
    missing = server.handle(_req(89, "resources/read", {"uri": "lanstack://nope"}))
    assert missing["error"]["code"] == -32002


def test_mcp_http_streamable_server_and_auth(sandbox, fake_php):
    """零依赖 Streamable HTTP MCP 端到端测试：/health、POST /mcp、通知 202、批量、Bearer Token。"""
    import urllib.error
    import urllib.request

    from core.mcp_http import McpHttpService

    svc = McpHttpService()
    url = svc.start("127.0.0.1", 0, token="secret-tok")
    base = url.rsplit("/mcp", 1)[0]
    try:
        # /health 免鉴权
        with urllib.request.urlopen(f"{base}/health", timeout=3) as resp:
            assert resp.status == 200
            health = json.loads(resp.read().decode("utf-8"))
            assert health["status"] == "ok" and health["tools"] >= 18

        # /mcp 缺 token 返回 401
        req_unauth = urllib.request.Request(
            url,
            data=json.dumps(_req(1, "tools/list")).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(req_unauth, timeout=3)
        assert exc_info.value.code == 401

        auth_headers = {
            "Content-Type": "application/json",
            "Authorization": "Bearer secret-tok",
        }
        # initialize + tools/list 批量请求
        batch_req = urllib.request.Request(
            url,
            data=json.dumps(
                [
                    _req(1, "initialize", {"protocolVersion": "2024-11-05"}),
                    _req(2, "tools/list"),
                ]
            ).encode("utf-8"),
            headers=auth_headers,
            method="POST",
        )
        with urllib.request.urlopen(batch_req, timeout=3) as resp:
            assert resp.status == 200
            assert resp.headers.get("Mcp-Session-Id")
            batch_out = json.loads(resp.read().decode("utf-8"))
            assert len(batch_out) == 2
            assert batch_out[0]["result"]["serverInfo"]["name"] == "lanstack"
            assert len(batch_out[1]["result"]["tools"]) >= 18

        # 纯通知返回 202 Accepted
        notif_req = urllib.request.Request(
            url,
            data=json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode("utf-8"),
            headers=auth_headers,
            method="POST",
        )
        with urllib.request.urlopen(notif_req, timeout=3) as resp:
            assert resp.status == 202
    finally:
        svc.stop()
        assert not svc.running


def test_settings_page_mcp_client_formats_and_http_toggle(qapp, sandbox):
    """设置页 MCP 卡片支持切换 VS Code / Codex / HTTP 格式与启停内置 HTTP 服务。"""
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication

    from core import mcp_http
    from gui.settings_page import SettingsPage

    page = SettingsPage()
    try:
        # 切换 VS Code 格式
        vscode_idx = page.mcp_client_combo.findData("vscode")
        page.mcp_client_combo.setCurrentIndex(vscode_idx)
        page._mcp_copy_json_btn.click()
        vscode_cfg = json.loads(QApplication.clipboard().text())
        assert vscode_cfg["servers"]["lanstack"]["type"] == "stdio"

        # 切换 Codex TOML 格式
        codex_idx = page.mcp_client_combo.findData("codex")
        page.mcp_client_combo.setCurrentIndex(codex_idx)
        page._mcp_copy_json_btn.click()
        assert "[mcp_servers.lanstack]" in QApplication.clipboard().text()

        # 开启内置 HTTP MCP（换一个高位临时端口避免与系统冲突）
        page.mcp_http_port.setValue(19899)
        page.mcp_http_switch.click()
        assert page._mcp_http_service.running
        assert mcp_http.load_mcp_settings().enabled is True
        assert "HTTP :19899" in page._mcp_badge.text()

        # 切换 HTTP 客户端格式
        http_idx = page.mcp_client_combo.findData("http")
        page.mcp_client_combo.setCurrentIndex(http_idx)
        page._mcp_copy_json_btn.click()
        http_cfg = json.loads(QApplication.clipboard().text())
        assert http_cfg["mcpServers"]["lanstack"]["url"] == "http://127.0.0.1:19899/mcp"

        # 关闭内置 HTTP MCP
        page.mcp_http_switch.click()
        assert not page._mcp_http_service.running
        assert mcp_http.load_mcp_settings().enabled is False
    finally:
        page.shutdown_workers()
