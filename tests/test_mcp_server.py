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
