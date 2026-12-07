"""零依赖 MCP stdio Server：把 LanStack 的站点 / PHP / Nginx 管理能力暴露给 AI 助手。

协议层只用标准库（JSON-RPC 2.0 over stdio，按 MCP 规范换行分帧），
业务层直接复用 core/ 里的管理器 —— 与 GUI 共用同一份配置和数据，
AI 改了什么，GUI 刷新后立刻可见。

运行方式：
- 源码：  python core/mcp_server.py
- 打包后：<LanStack.exe> --mcp
- 调试：  echo {"jsonrpc":"2.0","id":1,"method":"tools/list"} | python core/mcp_server.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# 直接以脚本运行（python core/mcp_server.py）时 sys.path 只有 core/ 目录，
# 手动把项目根补进去，工具实现里的 from core.xxx import 才能找到包
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "lanstack", "version": "0.3.0"}


def _tool(name: str, description: str, properties: dict, required: list[str] | None = None) -> dict:
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "required": required or [],
        },
    }


def _s(description: str) -> dict:
    return {"type": "string", "description": description}


def _i(description: str) -> dict:
    return {"type": "integer", "description": description}


TOOLS: list[dict] = [
    _tool("lanstack_status", "总览：Nginx 安装/运行状态与版本、当前 PHP 版本、已装版本、php-cgi 端口、站点数、hosts 记录数。", {}),
    _tool("lanstack_list_sites", "列出全部站点：名称、域名、端口、PHP 版本、根目录与 Nginx 运行状态。", {}),
    _tool(
        "lanstack_add_site",
        "新增站点：创建 site.json、生成 nginx 配置片段与入口 index.php；.local 域名自动写入 hosts；Nginx 在运行则自动重载并对齐 php-cgi。",
        {
            "name": _s("站点名（唯一标识，也是目录名）"),
            "host": _s("绑定域名，如 shop.local 或 127.0.0.1"),
            "port": _i("监听端口（HTTP 默认 80）"),
            "root": _s("网站根目录（物理路径，不存在会自动创建）"),
            "php_version": _s("PHP 版本号；缺省用当前激活版本"),
        },
        ["name", "host", "port", "root"],
    ),
    _tool(
        "lanstack_update_site",
        "更新站点域名/端口/根目录/PHP 版本；Nginx 在运行则自动重载。",
        {
            "name": _s("要更新的站点名"),
            "host": _s("新域名（缺省不变）"),
            "port": _i("新端口（缺省不变）"),
            "root": _s("新网站根目录（缺省不变）"),
            "php_version": _s("新 PHP 版本（缺省不变）"),
        },
        ["name"],
    ),
    _tool(
        "lanstack_remove_site",
        "删除站点（配置目录整体删除，网站文件不动）；对应 .local hosts 记录一并清理；Nginx 在运行则自动重载。",
        {"name": _s("要删除的站点名")},
        ["name"],
    ),
    _tool("lanstack_get_site_conf", "读取站点当前的 nginx 配置片段（data/sites/<名>/site.conf）。", {"name": _s("站点名")}, ["name"]),
    _tool(
        "lanstack_write_site_conf",
        "整体覆盖写入站点 nginx 配置片段并重建主配置；Nginx 在运行则自动重载。",
        {"name": _s("站点名"), "content": _s("完整的 server{...} 配置内容")},
        ["name", "content"],
    ),
    _tool(
        "lanstack_nginx",
        "Nginx 服务控制：action = start（启动）/ stop（停止）/ reload（重载配置）/ test（测试配置语法）。",
        {"action": {"type": "string", "enum": ["start", "stop", "reload", "test"], "description": "要执行的操作"}},
        ["action"],
    ),
    _tool("lanstack_list_php", "列出已安装 PHP 版本、当前激活版本与各自的 FastCGI 端口。", {}),
    _tool("lanstack_switch_php", "把当前 PHP 切换到指定已安装版本（CLI 与 FastCGI 同步）。", {"version": _s("目标版本号，如 8.4.27")}, ["version"]),
    _tool("lanstack_list_extensions", "列出某 PHP 版本 php.ini 的常用扩展及启用状态。", {"version": _s("PHP 版本号")}, ["version"]),
    _tool(
        "lanstack_set_extensions",
        "批量设置某 PHP 版本的扩展开关（一次写入 php.ini，自动备份）；restart_cgi=true 时同步重启全部 php-cgi。",
        {
            "version": _s("PHP 版本号"),
            "extensions": {
                "type": "object",
                "additionalProperties": {"type": "boolean"},
                "description": "扩展名到目标状态的映射，如 {\"curl\": true, \"xdebug\": false}",
            },
            "restart_cgi": {"type": "boolean", "description": "是否重启 php-cgi 使其生效（默认 true）"},
        },
        ["version", "extensions"],
    ),
    _tool("lanstack_list_hosts", "列出本工具写入系统 hosts 标记段的全部本地域名记录。", {}),
    _tool("lanstack_add_host", "向系统 hosts 写入一条 127.0.0.1 域名记录（需管理员权限；写入前自动备份）。", {"host": _s("本地域名，如 api.local")}, ["host"]),
    _tool("lanstack_remove_host", "从系统 hosts 标记段删除一条域名记录（需管理员权限）。", {"host": _s("要删除的域名")}, ["host"]),
    _tool(
        "lanstack_read_log",
        "读取运行日志尾部：kind = nginx-error / nginx-access。",
        {
            "kind": {"type": "string", "enum": ["nginx-error", "nginx-access"], "description": "日志类型"},
            "lines": _i("返回的尾部行数（默认 100）"),
        },
        ["kind"],
    ),
]


class _JsonRpcError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


class LanStackMcpServer:
    """可测试的协议处理核心：handle(消息) -> 响应（通知返回 None）。"""

    def handle(self, message: dict) -> dict | None:
        if not isinstance(message, dict):
            return self._error(None, -32600, "Invalid Request")
        method = str(message.get("method") or "")
        msg_id = message.get("id")
        if method.startswith("notifications/") or msg_id is None:
            return None  # 通知不需要响应
        try:
            result = self._dispatch(method, message.get("params") or {})
        except _JsonRpcError as exc:
            return self._error(msg_id, exc.code, str(exc))
        except Exception as exc:  # noqa: BLE001 — 任何内部错误都转成 JSON-RPC 错误
            return self._error(msg_id, -32603, f"Internal error: {exc}")
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    def _error(self, msg_id, code: int, message: str) -> dict:
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}

    def _dispatch(self, method: str, params: dict) -> dict:
        if method == "initialize":
            version = str(params.get("protocolVersion") or PROTOCOL_VERSION)
            return {
                "protocolVersion": version,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            }
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": TOOLS}
        if method == "tools/call":
            name = str(params.get("name") or "")
            arguments = params.get("arguments") or {}
            if not name:
                raise _JsonRpcError(-32602, "Missing tool name")
            return self._call_tool(name, arguments)
        raise _JsonRpcError(-32601, f"Method not found: {method}")

    # ---------- tools/call ----------

    def _call_tool(self, name: str, args: dict) -> dict:
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            return {
                "content": [{"type": "text", "text": f"未知工具：{name}"}],
                "isError": True,
            }
        try:
            text = handler(**args)
        except TypeError as exc:
            return {"content": [{"type": "text", "text": f"参数错误：{exc}"}], "isError": True}
        except Exception as exc:  # noqa: BLE001 — 工具内部错误按 MCP 约定放进 content
            return {"content": [{"type": "text", "text": f"执行失败：{exc}"}], "isError": True}
        return {"content": [{"type": "text", "text": text}], "isError": False}

    # ---------- 工具实现（按调用局部导入，保证与测试 sandbox / 热重载一致） ----------

    @staticmethod
    def _tool_lanstack_status() -> str:
        from core.cgi_manager import CgiManager
        from core.hosts_manager import HostsManager
        from core.php_manager import PHPManager
        from core.site_manager import SiteManager

        from core.nginx_manager import NginxManager

        nginx = NginxManager()
        php = PHPManager()
        installed = php.installed()
        active = php.active()
        cgi_ports = dict(CgiManager().running_ports())
        sites = SiteManager().list_sites()
        hosts = HostsManager().entries()
        if not nginx.installed():
            nginx_part = "Nginx 未安装"
        else:
            state = "运行中" if nginx.running() else "未运行"
            nginx_part = f"Nginx {nginx.version() or '?'} {state}"
        return json.dumps(
            {
                "nginx": nginx_part,
                "php_active": active or "未选择",
                "php_installed": installed,
                "php_cgi_ports": {f"{v}": p for v, p in sorted(cgi_ports.items())},
                "sites": len(sites),
                "hosts_entries": len(hosts),
            },
            ensure_ascii=False,
            indent=2,
        )

    @staticmethod
    def _tool_lanstack_list_sites() -> str:
        from core.nginx_manager import NginxManager
        from core.site_manager import SiteManager

        sites = SiteManager().list_sites()
        running = NginxManager().running()
        rows = [
            {
                "name": s.get("name", ""),
                "host": s.get("host", ""),
                "port": s.get("port", ""),
                "php": s.get("php", ""),
                "root": s.get("root", ""),
                "status": "运行中" if running else "已停止",
            }
            for s in sites
        ]
        return json.dumps(rows, ensure_ascii=False, indent=2)

    @staticmethod
    def _tool_lanstack_add_site(name: str, host: str, port: int, root: str, php_version: str = "") -> str:
        from core.cgi_manager import CgiManager
        from core.hosts_manager import HostsManager, is_local_domain
        from core.php_manager import PHPManager
        from core.site_manager import SiteManager

        from core.nginx_manager import NginxManager

        php = PHPManager()
        version = php_version or php.active()
        if not version:
            raise ValueError("没有已安装的 PHP 版本，无法创建站点")
        sites = SiteManager()
        site = sites.add(name, host, int(port), root, version)
        notes = [f"站点 {site['name']} 已创建（http://{site['host']}:{site['port']}）"]
        if is_local_domain(site["host"]):
            added = HostsManager().ensure("127.0.0.1", site["host"])
            notes.append(f"hosts 已{'写入' if added else '存在'} {site['host']}")
        nginx = NginxManager()
        if nginx.running():
            nginx.reload()
            notes.append("Nginx 配置已重载")
            started = CgiManager().sync_all()
            notes.append(f"php-cgi 已对齐 {len(started)} 个")
        else:
            notes.append("Nginx 未运行，启动后生效")
        return "\n".join(notes)

    @staticmethod
    def _tool_lanstack_update_site(
        name: str,
        host: str = "",
        port: int | None = None,
        root: str = "",
        php_version: str = "",
    ) -> str:
        from core.cgi_manager import CgiManager
        from core.site_manager import SiteManager

        from core.nginx_manager import NginxManager

        kwargs = {}
        if host:
            kwargs["host"] = host
        if port is not None:
            kwargs["port"] = int(port)
        if root:
            kwargs["root"] = root
        if php_version:
            kwargs["php_version"] = php_version
        site = SiteManager().update(name, **kwargs)
        notes = [f"站点 {name} 已更新"]
        nginx = NginxManager()
        if nginx.running():
            nginx.reload()
            CgiManager().sync_all()
            notes.append("Nginx 已重载，php-cgi 已对齐")
        return "\n".join(notes + [f"当前：http://{site['host']}:{site['port']} · PHP {site['php']}"])

    @staticmethod
    def _tool_lanstack_remove_site(name: str) -> str:
        from core.hosts_manager import HostsManager, is_local_domain
        from core.site_manager import SiteManager

        from core.nginx_manager import NginxManager

        site = SiteManager().get(name)
        if site is None:
            raise FileNotFoundError(f"站点 {name} 不存在")
        SiteManager().remove(name)
        notes = [f"站点 {name} 已删除（网站目录未动）"]
        host = str(site.get("host") or "").strip()
        if is_local_domain(host):
            still_used = any(
                str(s.get("host") or "").strip().lower() == host.lower()
                for s in SiteManager().list_sites()
            )
            if not still_used:
                HostsManager().remove(host)
                notes.append(f"hosts 记录 {host} 已清理")
        if NginxManager().running():
            NginxManager().reload()
            notes.append("Nginx 已重载")
        return "\n".join(notes)

    @staticmethod
    def _tool_lanstack_get_site_conf(name: str) -> str:
        from core.site_manager import SiteManager

        text = SiteManager().read_conf(name)
        return text or f"（站点 {name} 没有配置片段）"

    @staticmethod
    def _tool_lanstack_write_site_conf(name: str, content: str) -> str:
        from core.cgi_manager import CgiManager
        from core.site_manager import SiteManager

        from core.nginx_manager import NginxManager

        sites = SiteManager()
        if sites.get(name) is None:
            raise FileNotFoundError(f"站点 {name} 不存在")
        sites.write_conf(name, content)
        sites.write_nginx_conf()
        notes = [f"配置已写入 data/sites/{name}/site.conf"]
        if NginxManager().running():
            NginxManager().reload()
            CgiManager().sync_all()
            notes.append("Nginx 已重载并生效")
        return "\n".join(notes)

    @staticmethod
    def _tool_lanstack_nginx(action: str) -> str:
        from core.nginx_manager import NginxManager

        nginx = NginxManager()
        if action == "start":
            nginx.start()
            return "Nginx 已启动"
        if action == "stop":
            nginx.stop()
            return "Nginx 已停止"
        if action == "reload":
            nginx.reload()
            return "Nginx 配置已重载"
        if action == "test":
            out = nginx.test_config()
            return out or "nginx -t 通过"
        raise ValueError(f"不支持的操作：{action}（可用 start / stop / reload / test）")

    @staticmethod
    def _tool_lanstack_list_php() -> str:
        from core.cgi_manager import CgiManager
        from core.php_manager import PHPManager

        php = PHPManager()
        installed = php.installed()
        cgi_ports = dict(CgiManager().running_ports())
        rows = [
            {
                "version": v,
                "active": v == php.active(),
                "fastcgi_port": (f":{cgi_ports[v]}" if v in cgi_ports else f":{php.cgi_port(v)}（未运行）"),
            }
            for v in installed
        ]
        return json.dumps(rows, ensure_ascii=False, indent=2)

    @staticmethod
    def _tool_lanstack_switch_php(version: str) -> str:
        from core import events
        from core.php_manager import PHPManager

        php = PHPManager()
        php.use(version)
        events.publish("SUCCESS", "mcp", f"当前 PHP 已切换为 {version}")
        return f"当前 PHP 已切换为 {version}"

    @staticmethod
    def _tool_lanstack_list_extensions(version: str) -> str:
        from core.ini_editor import EXTENSIONS, IniEditor

        editor = IniEditor()
        enabled = editor.enabled_extensions(version)
        return json.dumps(
            {ext.name: ext.name in enabled for ext in EXTENSIONS},
            ensure_ascii=False,
            indent=2,
        )

    @staticmethod
    def _tool_lanstack_set_extensions(version: str, extensions: dict, restart_cgi: bool = True) -> str:
        from core.cgi_manager import CgiManager
        from core.ini_editor import IniEditor

        states = {str(k): bool(v) for k, v in (extensions or {}).items()}
        if not states:
            raise ValueError("extensions 不能为空")
        editor = IniEditor()
        backup = editor.set_extensions(version, states)
        notes = [f"php.ini 已写入（备份：{backup.name if backup else '—'}）"]
        if restart_cgi:
            restarted = CgiManager().restart_all()
            notes.append(f"已重启 {len(restarted)} 个 php-cgi")
        return "\n".join(notes)

    @staticmethod
    def _tool_lanstack_list_hosts() -> str:
        from core.hosts_manager import HostsManager

        rows = [{"ip": ip, "host": host} for ip, host in HostsManager().entries()]
        return json.dumps(rows, ensure_ascii=False, indent=2)

    @staticmethod
    def _tool_lanstack_add_host(host: str) -> str:
        from core.hosts_manager import HostsManager

        HostsManager().add("127.0.0.1", host)
        return f"hosts 已写入：127.0.0.1 → {host}"

    @staticmethod
    def _tool_lanstack_remove_host(host: str) -> str:
        from core.hosts_manager import HostsManager

        HostsManager().remove(host)
        return f"hosts 已删除：{host}"

    @staticmethod
    def _tool_lanstack_read_log(kind: str, lines: int = 100) -> str:
        from core.log_manager import nginx_logs

        label = {"nginx-error": "Nginx 错误日志", "nginx-access": "Nginx 访问日志"}.get(kind)
        if label is None:
            raise ValueError(f"不支持的日志类型：{kind}（可用 nginx-error / nginx-access）")
        log = next((lf for lf in nginx_logs() if lf.label == label), None)
        if log is None:
            return f"（未找到 {label}）"
        text = log.read()
        return "\n".join(text.splitlines()[-max(1, int(lines)):]) or "（日志为空）"


def serve() -> None:
    """stdio 主循环：按 MCP 规范逐行读 JSON-RPC，逐行写响应。"""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001 — 测试注入的 StringIO 没有 reconfigure
            pass
    server = LanStackMcpServer()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            _write({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            continue
        response = server.handle(message)
        if response is not None:
            _write(response)


def _write(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    serve()
