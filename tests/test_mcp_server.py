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
    assert "127.0.0.1:9804;" in conf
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
        lambda: [(4321, f'"{cgi_exe}" -b 127.0.0.1:9803')],
    )

    server = LanStackMcpServer()
    status = json.loads(
        server.handle(_req(50, "tools/call", {"name": "lanstack_status", "arguments": {}}))
        ["result"]["content"][0]["text"]
    )
    assert status["php_cgi_ports"] == {"8.3.36": 9803}

    php_rows = json.loads(
        server.handle(_req(51, "tools/call", {"name": "lanstack_list_php", "arguments": {}}))
        ["result"]["content"][0]["text"]
    )
    by_ver = {row["version"]: row for row in php_rows}
    assert by_ver["8.3.36"]["fastcgi_port"] == ":9803"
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
