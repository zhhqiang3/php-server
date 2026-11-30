"""应用内结构化事件流（内存态）。

设计稿的「日志 / 最近事件」展示的是工具自身的操作事件（启动、重载、保存、
hosts 写入失败…），而不是磁盘上的 nginx 日志文本。这里提供一个极轻的事件源：
各页面 publish，订阅方（目前是 Nginx 页）实时渲染；只保留最近 N 条，不落盘、
不引入依赖，也不会影响业务操作的成败。
"""

from __future__ import annotations

from collections import deque
from datetime import datetime
import weakref

MAX_EVENTS = 200

_history: deque[dict] = deque(maxlen=MAX_EVENTS)
_listeners: list = []


def publish(level: str, source: str, message: str) -> dict:
    """记录一条事件并同步通知订阅者。level: INFO/WARN/ERROR/SUCCESS/SYSTEM。"""
    event = {
        "time": datetime.now().strftime("%H:%M:%S"),
        "level": (level or "INFO").upper(),
        "source": source or "app",
        "message": str(message).strip(),
    }
    _history.append(event)
    for ref in list(_listeners):
        fn = ref() if isinstance(ref, weakref.ref) else ref
        if fn is None:
            continue
        try:
            fn(event)
        except Exception:  # noqa: BLE001 — 展示层异常不能打断业务操作
            pass
    return event


def subscribe(fn) -> None:
    """订阅事件；绑定方法用弱引用，页面销毁后自动失效。"""
    if hasattr(fn, "__self__") and hasattr(fn, "__func__"):
        ref = weakref.WeakMethod(fn)
    else:
        ref = weakref.ref(fn)
    _listeners.append(ref)
    # 顺手清理已经失效的订阅
    _listeners[:] = [r for r in _listeners if r() is not None]


def history(limit: int | None = None) -> list[dict]:
    items = list(_history)
    return items[-limit:] if limit else items


def clear() -> None:
    """清空历史；展示层由调用方自行重绘，事件源不反向依赖界面。"""
    _history.clear()


def format_line(event: dict) -> str:
    return f"[{event['time']}] [{event['level']}] [{event['source']}] {event['message']}"
