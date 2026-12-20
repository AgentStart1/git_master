"""Observe a short native log refresh independently of full-tree collection."""
import json
import hashlib
import sys
import time
import threading
import uuid

from accessibility import live_description, revision
from log_view import bind_controls, children, name, body_text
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
        self.window = logs.expected_window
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

    def children(self):
        # Enumerate status siblings afresh, never the virtualized rows.
        if sys.platform == "win32":
            return {n.element_info.automation_id for n in self.parent.children()}
        return {self.call("status", "sibling-id", n.get_accessible_id)
                for n in children(self, self.parent)}

    def check_window(self):
        assert not self.closed and self.logs.expected_window == self.window, "log window changed"
        assert self.nodes["logs-status"].window == self.window, "log window changed"

    def sample(self, viewport=False, *, full=False, number=None, newer_than=0):
        self.check_window()
        before = live_description(self.status)
        stamp = revision(before)
        if not stamp or stamp[1] <= newer_than:
            return None
        if number is not None:
            assert stamp[1] == number, f"missed refresh: expected {number}, observed {stamp[0]} {stamp[1]}"
        status = name(self.status)
        assert status, "missing native log status name"
        data = dict(stamp=stamp, error="Cannot read" in status, pending=None)
        if viewport or full:
            state = live_description(self.viewport)
            assert state in ("跟随中", "已暂停", "有待显示的更新")
            data["pending"] = state == "有待显示的更新"
        if full:
            ids = self.children()
            assert "logs-status" in ids, "lost status node"
            data.update(text=body_text(self.content), path=live_description(self.select),
                        truncated="logs-truncated" in ids)
            assert isinstance(data["text"], str) and data["path"]
        after = live_description(self.status)
        self.check_window()
        if before != after:
            self.record("discard", stage="status", before=stamp, after=revision(after))
            assert number is None, "missed refresh during property reads"
            return None
        return data

    def expect(self, kind, *, error, number=None, pending=None, newer_than=0, full=False):
        deadline = time.perf_counter() + 4
        while time.perf_counter() < deadline:
            self.pump()
            result = self.call("completion", "status-bracket", lambda: self.sample(
                pending is not None, full=full, number=number, newer_than=newer_than))
            if result:
                actual, seq = result["stamp"]
                fields = dict(kind=actual, seq=seq, error=result["error"], pending=result["pending"])
                if full:
                    raw = result["text"].encode()
                    fields.update(size=len(raw), sha256=hashlib.sha256(raw).hexdigest(),
                                  truncated=result["truncated"])
                self.record("status", **fields)
                assert actual == kind, f"expected {kind}, observed {actual}"
                assert result["error"] == error, ("expected native read failure" if error else
                                                 "unexpected native read error state: first refresh failed")
                if pending is not None:
                    assert result["pending"] == pending, "unexpected native buffer state"
                return result
            self.wake.wait(0.01)
            if sys.platform == "win32":
                self.wake.clear()
        raise AssertionError(f"no stable native {kind} completion")

    def fresh_auto(self, error, *, full=False):
        current = self.sample()
        result = self.expect("自动读取", error=error, full=full,
                             newer_than=current["stamp"][1] if current else 0)
        return result if full else result["stamp"][1]
