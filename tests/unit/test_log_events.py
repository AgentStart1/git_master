from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import threading
import time

import pytest
from driver import App
from log_events import AtspiPump


def test_owner_pumps_only_bound_notifications_without_accessing_status():
    calls = []
    active = []
    queued = []
    registry = SimpleNamespace(
        registerEventListener=lambda cb, *k: active.append(cb),
        deregisterEventListener=lambda cb, *k: active.remove(cb))

    def iterate(block):
        assert not block and threading.current_thread() is threading.main_thread()
        if queued:
            active[0](queued.pop(0))
            return True
        return False

    old = object()
    for _ in range(3):
        status = object()  # No accessible methods, including cache and name.
        probe = SimpleNamespace(start=time.perf_counter(), status=status,
                                call=lambda stage, api, operation: operation(),
                                record=lambda event, **kw: calls.append((event, kw)))
        pump = AtspiPump(probe, registry, SimpleNamespace(iteration=iterate))
        cb, = active
        queued.extend(SimpleNamespace(source=s, type="description", any_data=payload)
                      for s, payload in [(old, "ignored"), (status, "手动刷新 00:00:01.000 · 第 7 次")])
        assert pump.pump()
        assert calls[-1][1]["payload"] == ("手动刷新", 7)
        cb(SimpleNamespace(source=status, type="name", any_data="private path"))
        assert len(pump.inbox) == 1
        with ThreadPoolExecutor(max_workers=1) as pool, pytest.raises(AssertionError):
            pool.submit(pump.pump).result()
        pump.close()
        cb(SimpleNamespace(source=status))
        assert not pump.inbox and not active
        old = status
    assert [e for e, _ in calls] == ["notification", "unsubscribed"] * 3
    assert "private" not in str(calls)


def test_unsubscribe_failure_still_terminates_the_owned_app():
    app = App.__new__(App)
    lifecycle = []
    def fail():
        raise RuntimeError("deregister")
    app.listeners = SimpleNamespace(close=fail)
    app.proc = SimpleNamespace(poll=lambda: None, terminate=lambda: lifecycle.append("terminate"),
                               wait=lambda timeout: lifecycle.append("wait"))
    app.output = SimpleNamespace(close=lambda: lifecycle.append("close"))
    with pytest.raises(RuntimeError, match="deregister"):
        app.close()
    assert lifecycle == ["terminate", "wait", "close"]
