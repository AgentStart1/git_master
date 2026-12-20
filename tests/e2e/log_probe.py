"""Observe a short native log refresh independently of full-tree collection."""
import json
import hashlib
import sys
import time
import threading
import uuid

from accessibility import live_description, revision
from log_view import bind_controls, children
from log_events import subscribe


class LogProbe:
    def __init__(self, logs):
        self.logs = logs
        self.start = time.perf_counter()
        self.token = uuid.uuid4().hex[:12]
        from driver import wait_for
        self.closed = False
        if sys.platform != "win32":
            assert threading.current_thread() is threading.main_thread()
            self.calls = logs.listeners.enter_context(
                (logs.artifacts / "native-calls.jsonl").open("ab", buffering=0))
        logs.listeners.callback(setattr, self, "closed", True)
        self.nodes = nodes = wait_for(lambda: bind_controls(logs), description="log controls")
        self.interruptions = 0
        self.status = nodes["logs-status"].native
        self.viewport = nodes["logs-viewport"].native
        assert logs.expected_window == nodes["logs-status"].window
        assert all(n.window == logs.expected_window for n in nodes.values())
        self.refresh = nodes["logs-refresh"]
        self.follow = nodes["logs-follow"]
        self.content = nodes["logs-content"].native
        self.select = nodes["logs-select"].native
        self.parent = nodes["logs-status"].parent
        if self.parent is None:
            self.parent = self.status.parent() if sys.platform == "win32" else logs.expected_window
        self.wake = self.call("listener", "subscribe", lambda: subscribe(self))
        logs.probe = self

    def record(self, event, **fields):
        row = dict(window=self.token, ms=round((time.perf_counter() - self.start) * 1000, 2),
                   event=event, **fields)
        with (self.logs.artifacts / "native-refresh.jsonl").open("a", encoding="utf8") as out:
            print(json.dumps(row, ensure_ascii=False), file=out)

    def pump(self):
        if sys.platform != "win32":
            self.wake.pump()

    def call(self, stage, api, operation, index=None):
        if sys.platform == "win32":
            return operation()
        assert threading.current_thread() is threading.main_thread() and not self.closed
        started = time.perf_counter()
        fields = dict(window=self.token, thread=threading.get_native_id(), stage=stage,
                      api=api, index=index, ms=round((started - self.start) * 1000, 2))

        def write(**extra):
            self.calls.write((json.dumps({**fields, **extra}) + "\n").encode())

        write(event="enter")
        try:
            value = operation()
        except Exception as error:
            write(event="error", error=type(error).__name__,
                  elapsed_ms=round((time.perf_counter() - started) * 1000, 2))
            raise
        write(event="return", elapsed_ms=round((time.perf_counter() - started) * 1000, 2))
        return value

    def point(self, key, fraction, scroll):
        from driver import wait_for

        def target():
            assert not self.closed, "closed log window"
            node = self.nodes[key]
            assert node.window == self.logs.expected_window
            if sys.platform != "win32":
                node.native.clear_cache()
            if not scroll and not (node.enabled and node.can_activate):
                return None
            bounds = node.live_bounds()
            if min(bounds[2:]) > 0:
                return self.logs.screen_point(key, bounds, fraction)

        return wait_for(target, description=f"live log target {key}")

    def click(self, key="logs-refresh"):
        import pyautogui
        assert not self.closed, "closed log window"
        button = {"logs-refresh": self.refresh, "logs-follow": self.follow}[key]
        assert button.enabled and button.can_activate
        point = self.logs.screen_point(key, button.live_bounds())
        self.record("click", control=key)
        pyautogui.click(*point, _pause=False)

    def sample(self, viewport=False):
        before = live_description(self.status)
        stamp = revision(before)
        if not stamp:
            return None
        if sys.platform == "win32":
            name = self.status.element_info.element.CurrentName
        else:
            self.status.clear_cache()
            name = self.status.name
        pending = live_description(self.viewport) == "有待显示的更新" if viewport else None
        after = live_description(self.status)
        if before != after:
            if hasattr(self, "logs"):
                self.record("discard", stage="status", before=stamp, after=revision(after))
            return None
        assert name, "missing native log status name"
        return (*stamp, "Cannot read" in name, pending)

    def expect(self, kind, *, error, number=None, pending=None, newer_than=0):
        deadline = time.perf_counter() + 4
        while time.perf_counter() < deadline:
            self.pump()
            result = self.call("completion", "status-bracket", lambda: self.sample(pending is not None))
            if result:
                actual, seq, failed, buffered = result
                if seq > newer_than:
                    self.record("status", kind=actual, seq=seq, error=failed, pending=buffered)
                    if number is not None:
                        assert seq == number, f"missed refresh: expected {number}, observed {actual} {seq}"
                    assert actual == kind, f"expected {kind}, observed {actual}"
                    assert failed == error, ("expected native read failure" if error else
                                             "unexpected native read error state: first refresh failed")
                    if pending is not None:
                        assert buffered == pending, "unexpected native buffer state"
                    return seq
            self.wake.wait(0.01)
            if sys.platform == "win32":
                self.wake.clear()
        raise AssertionError(f"no stable native {kind} completion")

    def fresh_auto(self, error):
        current = self.sample()
        return self.expect("自动读取", error=error, newer_than=current[1] if current else 0)

    def stamp(self):
        return self.logs.expected_window, live_description(self.status)

    def children(self):
        # Enumerate status siblings afresh, never the virtualized rows.
        if sys.platform == "win32":
            return {n.element_info.automation_id for n in self.parent.children()}
        return {self.call("status", "sibling-id", n.get_accessible_id)
                for n in children(self, self.parent)}

    def read(self, interrupt=None):
        for attempt in range(3):
            started = time.perf_counter()
            before = live_description(self.status)
            stamp = revision(before)
            assert stamp, "refresh still in progress"
            ids = self.children()
            assert "logs-status" in ids, "lost status node"
            if interrupt and attempt == 0:
                interrupt()
            if sys.platform == "win32":
                body = self.content.element_info.element.GetCurrentPropertyValue(30045)
            else:
                body = live_description(self.content)
            path = live_description(self.select)
            sample = self.sample(viewport=True)
            end = live_description(self.status)
            elapsed = round((time.perf_counter() - started) * 1000, 2)
            if end != before or not sample or sample[:2] != stamp:
                self.record("discard", before=stamp, after=revision(end), duration_ms=elapsed)
                continue
            _, number, error, pending = sample
            assert isinstance(body, str) and path, "missing log text or path"
            truncated = "logs-truncated" in ids
            data = body.encode()
            self.record("compact", kind=stamp[0], seq=number, error=error, pending=pending,
                        truncated=truncated, retries=attempt, duration_ms=elapsed,
                        size=len(data), sha256=hashlib.sha256(data).hexdigest())
            return dict(text=body, path=path, stamp=stamp, error=error, pending=pending,
                        truncated=truncated, retries=attempt)
        raise AssertionError("three crossed native reads")
