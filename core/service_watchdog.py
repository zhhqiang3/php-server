"""服务守护（Watchdog）：定期巡检 Nginx 与 php-cgi，异常退出时按指数退避自动拉起并支持熔断。"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from core.site_manager import cgi_port_for

DEFAULT_BACKOFF: tuple[float, ...] = (1.0, 3.0, 10.0, 30.0)
DEFAULT_MAX_FAILURES = 5


@dataclass(frozen=True)
class WatchdogEvent:
    """一次守护巡检中产生的状态变化事件。"""

    level: str  # "INFO" | "SUCCESS" | "WARN" | "ERROR"
    service: str  # e.g. "nginx" or "php-cgi:8.3.36:32903"
    message: str
    tripped: bool = False


@dataclass
class _ServiceState:
    failures: int = 0
    next_retry_at: float = 0.0
    tripped: bool = False
    last_error: str = ""


class ServiceWatchdog:
    """监控用户期望运行的服务：区分手动停止与意外崩溃，防止死循环重启风暴。"""

    def __init__(
        self,
        nginx,
        cgi,
        *,
        backoff: tuple[float, ...] = DEFAULT_BACKOFF,
        max_failures: int = DEFAULT_MAX_FAILURES,
    ) -> None:
        self.nginx = nginx
        self.cgi = cgi
        self._backoff = backoff or (1.0,)
        self._max_failures = max(1, int(max_failures))
        self._lock = threading.Lock()
        self._desired_running = False
        self._states: dict[str, _ServiceState] = {}

    @property
    def desired_running(self) -> bool:
        with self._lock:
            return self._desired_running

    def set_desired_running(self, running: bool, *, reset: bool = False) -> None:
        """设置期望运行状态（手动启动传 True，手动停止传 False）。"""
        with self._lock:
            self._desired_running = bool(running)
            if reset or running:
                self._states.clear()

    def reset(self) -> None:
        """清空所有服务的退避与熔断状态。"""
        with self._lock:
            self._states.clear()

    def state_of(self, service: str) -> _ServiceState | None:
        with self._lock:
            st = self._states.get(service)
            return _ServiceState(st.failures, st.next_retry_at, st.tripped, st.last_error) if st else None

    def _backoff_delay(self, failures: int) -> float:
        idx = min(max(failures - 1, 0), len(self._backoff) - 1)
        return self._backoff[idx]

    def _record_healthy(self, service: str) -> None:
        with self._lock:
            st = self._states.get(service)
            if st is not None:
                st.failures = 0
                st.next_retry_at = 0.0
                st.tripped = False
                st.last_error = ""

    def _should_attempt(self, service: str, now: float) -> bool:
        with self._lock:
            st = self._states.get(service)
            if st is None:
                return True
            if st.tripped:
                return False
            return now >= st.next_retry_at

    def _record_failure(self, service: str, err: str, now: float) -> WatchdogEvent:
        with self._lock:
            st = self._states.setdefault(service, _ServiceState())
            st.failures += 1
            st.last_error = err
            if st.failures >= self._max_failures:
                st.tripped = True
                st.next_retry_at = float("inf")
                return WatchdogEvent(
                    level="ERROR",
                    service=service,
                    message=f"{service} 连续重启失败 {st.failures} 次，已暂停自动拉起（熔断）：{err}",
                    tripped=True,
                )
            delay = self._backoff_delay(st.failures)
            st.next_retry_at = now + delay
            return WatchdogEvent(
                level="WARN",
                service=service,
                message=f"{service} 自动拉起失败（第 {st.failures}/{self._max_failures} 次，{delay:.0f}s 后重试）：{err}",
            )

    def _record_recovered(self, service: str) -> WatchdogEvent:
        with self._lock:
            self._states[service] = _ServiceState()
        return WatchdogEvent(
            level="SUCCESS",
            service=service,
            message=f"检测到 {service} 已退出，守护进程已自动拉起",
        )

    def _wanted_cgi(self) -> list[tuple[str, int]]:
        """返回当前站点配置所需的去重 (version, port) 列表。"""
        wanted: dict[int, str] = {}
        try:
            sites = self.cgi.sites.list_sites()
        except Exception:  # noqa: BLE001
            return []
        for site in sites:
            version = site.get("php") or self.cgi.php.active()
            if not version:
                continue
            cgi_exe = self.cgi.php.cgi_exe(version)
            if cgi_exe is None:
                continue
            port = cgi_port_for(site, self.cgi.php)
            wanted[port] = cgi_exe.parent.name
        return sorted((ver, port) for port, ver in wanted.items())

    def check_once(self, now: float | None = None) -> list[WatchdogEvent]:
        """执行一次巡检；仅在 desired_running=True 时尝试自动拉起挂掉的服务。"""
        with self._lock:
            if not self._desired_running:
                return []
        ts = time.monotonic() if now is None else now
        events: list[WatchdogEvent] = []

        # 1. 检查 Nginx
        if self.nginx.installed():
            svc = "nginx"
            if self.nginx.running():
                self._record_healthy(svc)
            elif self._should_attempt(svc, ts):
                try:
                    self.nginx.start()
                    events.append(self._record_recovered(svc))
                except Exception as exc:  # noqa: BLE001
                    events.append(self._record_failure(svc, str(exc), ts))

        # 2. 检查全部站点所需的 php-cgi 端口
        wanted = self._wanted_cgi()
        active_services = {"nginx"}
        for version, port in wanted:
            svc = f"php-cgi:{version}:{port}"
            active_services.add(svc)
            healthy = (
                self.cgi.is_healthy(port)
                if hasattr(self.cgi, "is_healthy")
                else self.cgi.alive(port)
            )
            if healthy:
                self._record_healthy(svc)
            elif self._should_attempt(svc, ts):
                try:
                    if hasattr(self.cgi, "cleanup_port"):
                        self.cgi.cleanup_port(port)
                    self.cgi.start(version, port)
                    events.append(self._record_recovered(svc))
                except Exception as exc:  # noqa: BLE001
                    events.append(self._record_failure(svc, str(exc), ts))

        # 清理已移除站点的历史状态
        with self._lock:
            for key in list(self._states):
                if key not in active_services:
                    self._states.pop(key, None)

        return events
