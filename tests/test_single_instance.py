"""单实例控制：第二次启动不再开新窗口，而是通知已有实例显示窗口并退出。"""

from __future__ import annotations

import time
import uuid

import pytest

pytest.importorskip("PyQt6")

from core.single_instance import SingleInstance, default_server_name  # noqa: E402


def _wait_for(qapp, cond, timeout: float = 3.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def test_default_server_name_is_stable_and_safe():
    name = default_server_name()
    assert name == default_server_name()
    assert name.startswith("LanStack-php-server-")
    assert name.isascii() and " " not in name


def test_second_instance_notifies_first_and_exits(qapp):
    name = f"LanStack-test-{uuid.uuid4().hex[:10]}"
    first = SingleInstance(name)
    try:
        assert first.try_acquire() is True
        got: list[int] = []
        first.activated.connect(lambda: got.append(1))

        second = SingleInstance(name)
        assert second.try_acquire() is False
        assert _wait_for(qapp, lambda: bool(got)), "已有实例应收到激活通知"
    finally:
        first.close()


def test_acquire_again_after_first_closes(qapp):
    name = f"LanStack-test-{uuid.uuid4().hex[:10]}"
    first = SingleInstance(name)
    assert first.try_acquire() is True
    first.close()
    assert first.try_acquire() is True
    first.close()


def test_close_is_idempotent():
    inst = SingleInstance(f"LanStack-test-{uuid.uuid4().hex[:10]}")
    inst.close()
    inst.close()