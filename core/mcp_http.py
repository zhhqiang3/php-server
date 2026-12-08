"""零依赖 MCP Streamable HTTP Server：让不支持 stdio 的软件（Dify / n8n / 浏览器插件 / 远程 Agent）
也能通过 HTTP 端点访问 LanStack 的全部 MCP 工具与资源。

完全基于 Python 标准库 http.server.ThreadingHTTPServer，无任何第三方依赖。
复用 core.mcp_server.LanStackMcpServer，与 stdio 模式及 GUI 共用同一份业务层与数据。

运行方式：
- 命令行：python core/mcp_http.py [--host 127.0.0.1] [--port 9899] [--token SECRET]
- 打包后：<LanStack.exe> --mcp-http [127.0.0.1:9899] [--mcp-token SECRET]
- GUI 内：在「设置 -> MCP 集成」中一键开启内置 HTTP MCP 服务
"""

from __future__ import annotations

import json
import secrets
import sys
import threading
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from core.mcp_server import PROTOCOL_VERSION, SERVER_INFO, TOOLS, LanStackMcpServer
from core.paths import load_config, save_config

DEFAULT_HTTP_HOST = "127.0.0.1"
DEFAULT_HTTP_PORT = 9899
MAX_BODY_BYTES = 2 * 1024 * 1024  # 2 MiB，足够写入任意 site.conf / php.ini


@dataclass(frozen=True)
class McpHttpSettings:
    enabled: bool = False
    host: str = DEFAULT_HTTP_HOST
    port: int = DEFAULT_HTTP_PORT
    token: str = ""

    @property
    def endpoint_url(self) -> str:
        return f"http://{self.host}:{self.port}/mcp"


def load_mcp_settings() -> McpHttpSettings:
    """从 config.yaml 读取 mcp.http 配置。"""
    cfg = load_config()
    raw = cfg.get("mcp")
    if not isinstance(raw, dict):
        raw = {}
    host = str(raw.get("http_host") or DEFAULT_HTTP_HOST).strip() or DEFAULT_HTTP_HOST
    try:
        port = int(raw.get("http_port", DEFAULT_HTTP_PORT))
    except (TypeError, ValueError):
        port = DEFAULT_HTTP_PORT
    if not (1 <= port <= 65535):
        port = DEFAULT_HTTP_PORT
    return McpHttpSettings(
        enabled=bool(raw.get("http_enabled", False)),
        host=host,
        port=port,
        token=str(raw.get("http_token") or "").strip(),
    )


def save_mcp_settings(
    *,
    enabled: bool | None = None,
    host: str | None = None,
    port: int | None = None,
    token: str | None = None,
) -> McpHttpSettings:
    """持久化 MCP HTTP 配置到 config.yaml。"""
    cfg = load_config()
    sec = cfg.setdefault("mcp", {})
    if not isinstance(sec, dict):
        sec = {}
        cfg["mcp"] = sec
    if enabled is not None:
        sec["http_enabled"] = bool(enabled)
    if host is not None:
        sec["http_host"] = str(host).strip() or DEFAULT_HTTP_HOST
    if port is not None:
        p = int(port)
        if not (1 <= p <= 65535):
            raise ValueError(f"无效端口号：{port}")
        sec["http_port"] = p
    if token is not None:
        sec["http_token"] = str(token).strip()
    save_config(cfg)
    return load_mcp_settings()


class _McpThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        mcp: LanStackMcpServer,
        *,
        token: str = "",
    ) -> None:
        self.mcp = mcp
        self.mcp_lock = threading.Lock()
        self.auth_token = (token or "").strip()
        self.session_id = secrets.token_hex(12)
        super().__init__(server_address, _McpHttpHandler)


class _McpHttpHandler(BaseHTTPRequestHandler):
    server: _McpThreadingHTTPServer  # type: ignore[assignment]

    def log_message(self, format: str, *args) -> None:  # noqa: A002 — stdlib 签名
        # 避免污染 stderr（在 GUI 后台线程或打包 exe 中无控制台）
        return

    def _send_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header(
            "Access-Control-Allow-Headers",
            "Content-Type, Authorization, Mcp-Session-Id, Accept",
        )
        self.send_header("Access-Control-Expose-Headers", "Mcp-Session-Id")

    def _drain_body(self) -> None:
        """Windows TCP 协议栈在 socket 仍有未读请求体时直接关闭连接会发 RST（WinError 10053），
        返回 401/404 等早退响应前先排空小体积请求体，确保客户端能完整读到错误响应。
        """
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return
        if 0 < length <= MAX_BODY_BYTES:
            try:
                self.rfile.read(length)
            except OSError:
                pass

    def _send_json(
        self,
        status: int,
        payload: dict | list,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()

    def _send_empty(self, status: int, *, extra_headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self._send_cors_headers()
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.flush()

    def _check_auth(self) -> bool:
        expected = self.server.auth_token
        if not expected:
            return True
        auth = str(self.headers.get("Authorization") or "").strip()
        if auth.startswith("Bearer ") and secrets.compare_digest(auth[7:].strip(), expected):
            return True
        self._drain_body()
        self._send_json(
            HTTPStatus.UNAUTHORIZED,
            {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32001, "message": "Unauthorized: invalid or missing Bearer token"},
            },
        )
        return False

    def _clean_path(self) -> str:
        return urlparse(self.path).path.rstrip("/") or "/"

    def do_OPTIONS(self) -> None:  # noqa: N802 — BaseHTTPRequestHandler 约定
        self._send_empty(HTTPStatus.NO_CONTENT)

    def do_GET(self) -> None:  # noqa: N802
        path = self._clean_path()
        if path == "/health":
            self._send_json(
                HTTPStatus.OK,
                {
                    "status": "ok",
                    "server": SERVER_INFO,
                    "protocolVersion": PROTOCOL_VERSION,
                    "tools": len(TOOLS),
                    "endpoint": "/mcp",
                },
            )
            return
        if path == "/mcp":
            if not self._check_auth():
                return
            self._send_json(
                HTTPStatus.OK,
                {
                    "server": SERVER_INFO,
                    "protocolVersion": PROTOCOL_VERSION,
                    "transport": "streamable-http",
                    "endpoint": "/mcp",
                    "tools": len(TOOLS),
                },
                extra_headers={"Mcp-Session-Id": self.server.session_id},
            )
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found; use POST /mcp or GET /health"})

    def do_DELETE(self) -> None:  # noqa: N802
        if self._clean_path() != "/mcp":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        if not self._check_auth():
            return
        self._send_empty(HTTPStatus.NO_CONTENT)

    def do_POST(self) -> None:  # noqa: N802
        if self._clean_path() != "/mcp":
            self._drain_body()
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found; use POST /mcp"})
            return
        if not self._check_auth():
            return

        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Invalid Content-Length"}},
            )
            return
        if length <= 0 or length > MAX_BODY_BYTES:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Invalid request body size"}},
            )
            return

        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
            )
            return

        session_hdr = {"Mcp-Session-Id": self.server.session_id}
        if isinstance(payload, list):
            if not payload:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Empty batch"}},
                )
                return
            responses = []
            with self.server.mcp_lock:
                for item in payload:
                    resp = self.server.mcp.handle(item)
                    if resp is not None:
                        responses.append(resp)
            if not responses:
                self._send_empty(HTTPStatus.ACCEPTED, extra_headers=session_hdr)
            else:
                self._send_json(HTTPStatus.OK, responses, extra_headers=session_hdr)
            return

        with self.server.mcp_lock:
            resp = self.server.mcp.handle(payload)
        if resp is None:
            self._send_empty(HTTPStatus.ACCEPTED, extra_headers=session_hdr)
        else:
            self._send_json(HTTPStatus.OK, resp, extra_headers=session_hdr)


class McpHttpService:
    """后台线程托管的 MCP Streamable HTTP 服务，供 GUI 随时启停与测试使用。"""

    def __init__(self) -> None:
        self._httpd: _McpThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._host = DEFAULT_HTTP_HOST
        self._port = DEFAULT_HTTP_PORT
        self._token = ""

    @property
    def running(self) -> bool:
        return self._httpd is not None and self._thread is not None and self._thread.is_alive()

    @property
    def host(self) -> str:
        return self._host

    @property
    def bound_port(self) -> int:
        if self._httpd is not None:
            return int(self._httpd.server_address[1])
        return self._port

    @property
    def url(self) -> str:
        return f"http://{self._host}:{self.bound_port}/mcp"

    def start(
        self,
        host: str = DEFAULT_HTTP_HOST,
        port: int = DEFAULT_HTTP_PORT,
        *,
        token: str = "",
    ) -> str:
        if self.running:
            if self._host == host and self.bound_port == port and self._token == token:
                return self.url
            self.stop()
        mcp = LanStackMcpServer()
        httpd = _McpThreadingHTTPServer((host, int(port)), mcp, token=token)
        thread = threading.Thread(target=httpd.serve_forever, name="lanstack-mcp-http", daemon=True)
        thread.start()
        self._httpd = httpd
        self._thread = thread
        self._host = host
        self._port = int(httpd.server_address[1])
        self._token = token
        return self.url

    def stop(self) -> None:
        httpd = self._httpd
        thread = self._thread
        self._httpd = None
        self._thread = None
        if httpd is not None:
            try:
                httpd.shutdown()
            except Exception:  # noqa: BLE001
                pass
            try:
                httpd.server_close()
            except Exception:  # noqa: BLE001
                pass
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)


def parse_http_cli_args(argv: list[str]) -> tuple[str, int, str]:
    """解析 --mcp-http [host:port | port] / --host / --port / --token 参数。"""
    settings = load_mcp_settings()
    host = settings.host
    port = settings.port
    token = settings.token

    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--mcp-http" and i + 1 < len(argv) and not argv[i + 1].startswith("-"):
            val = argv[i + 1].strip()
            if ":" in val:
                h, _, p_str = val.rpartition(":")
                if h:
                    host = h
                if p_str.isdigit():
                    port = int(p_str)
            elif val.isdigit():
                port = int(val)
            i += 2
            continue
        if arg in ("--host", "--mcp-host") and i + 1 < len(argv):
            host = argv[i + 1].strip() or host
            i += 2
            continue
        if arg in ("--port", "--mcp-port") and i + 1 < len(argv) and argv[i + 1].isdigit():
            port = int(argv[i + 1])
            i += 2
            continue
        if arg in ("--token", "--mcp-token") and i + 1 < len(argv):
            token = argv[i + 1].strip()
            i += 2
            continue
        i += 1
    return host, port, token


def serve_http(
    host: str = DEFAULT_HTTP_HOST,
    port: int = DEFAULT_HTTP_PORT,
    *,
    token: str = "",
) -> None:
    """前台阻塞运行 Streamable HTTP MCP Server（Ctrl+C 优雅退出）。"""
    mcp = LanStackMcpServer()
    httpd = _McpThreadingHTTPServer((host, int(port)), mcp, token=token)
    actual_port = httpd.server_address[1]
    if sys.stderr is not None:
        sys.stderr.write(f"LanStack MCP HTTP listening on http://{host}:{actual_port}/mcp\n")
        sys.stderr.flush()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    h, p, tok = parse_http_cli_args(sys.argv[1:])
    serve_http(h, p, token=tok)
