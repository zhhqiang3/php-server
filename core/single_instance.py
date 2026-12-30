"""单实例控制：同一用户重复启动时，只激活已有窗口，不再新开第二个实例。

实现用 Qt 本地套接字（Windows 上是命名管道，随进程退出自动清理）：

- 第一个实例：``try_acquire()`` 成功后在本地监听一个按用户名区分名字的
  ``QLocalServer``；
- 后续启动的实例：``try_acquire()`` 先尝试连接该名字，连上就写入 ``show``
  并返回 ``False``，由调用方直接退出；第一个实例收到连接后发出 ``activated``，
  主窗口据此从托盘/最小化恢复并置前。
"""

from __future__ import annotations

import getpass
import hashlib
import os
import sys

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtNetwork import QLocalServer, QLocalSocket


def default_server_name() -> str:
    """按当前用户名生成稳定的本地服务名（同一用户重复启动才能互相识别）。"""
    user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    if not user:
        try:
            user = getpass.getuser()
        except Exception:  # noqa: BLE001 — 取不到用户名时退回固定值
            user = "user"
    digest = hashlib.sha1(user.encode("utf-8")).hexdigest()[:8]
    return f"LanStack-php-server-{digest}"


class SingleInstance(QObject):
    """单实例检测与激活通知。"""

    activated = pyqtSignal()

    def __init__(self, name: str | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._name = name or default_server_name()
        self._server: QLocalServer | None = None

    @property
    def name(self) -> str:
        return self._name

    @staticmethod
    def _notify_existing(name: str, timeout_ms: int = 400) -> bool:
        """尝试通知已运行的实例显示窗口；没有实例在监听时返回 False。"""
        sock = QLocalSocket()
        sock.connectToServer(name)
        if not sock.waitForConnected(timeout_ms):
            return False
        sock.write(b"show")
        sock.flush()
        sock.waitForBytesWritten(timeout_ms)
        sock.disconnectFromServer()
        return True

    def try_acquire(self) -> bool:
        """尝试成为唯一实例。

        返回 ``True``：本进程是第一个实例，可以继续创建主窗口；
        返回 ``False``：已有实例在运行（已通知它显示窗口），本进程应直接退出。
        """
        if self._notify_existing(self._name):
            return False
        # Windows 命名管道随进程销毁自动消失；其它平台清理可能残留的套接字文件
        if sys.platform != "win32":
            QLocalServer.removeServer(self._name)
        server = QLocalServer(self)
        if server.listen(self._name):
            server.newConnection.connect(self._on_new_connection)
            self._server = server
            return True
        # 监听失败：可能刚好有另一个实例抢先监听成功，再通知一次
        if self._notify_existing(self._name):
            return False
        # 其它原因无法监听时不阻塞启动，避免程序完全打不开
        return True

    def _on_new_connection(self) -> None:
        server = self._server
        if server is None:
            return
        while server.hasPendingConnections():
            conn = server.nextPendingConnection()
            if conn is None:
                break
            conn.waitForReadyRead(200)
            conn.readAll()
            conn.disconnectFromServer()
            conn.deleteLater()
        self.activated.emit()

    def close(self) -> None:
        """释放监听（退出或测试清理用）。"""
        if self._server is not None:
            self._server.close()
            self._server = None