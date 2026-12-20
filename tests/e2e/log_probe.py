"""Observe a short native log refresh independently of full-tree collection."""
import json
import re
import sys
import time
import uuid

from accessibility import controls, _description


def revision(stamp):
    match = re.fullmatch(r"(自动读取|手动刷新) [0-9:.]+ · 第 ([0-9]+) 次", stamp)
    if match:
        return match[1], int(match[2])


def live_description(item):
    if sys.platform != "win32":
        import pyatspi
        item.clear_cache()
        assert not item.getState().contains(pyatspi.STATE_DEFUNCT), "defunct log node"
    return _description(item)


class LogProbe:
    def __init__(self, logs):
        self.logs = logs
        self.start = time.perf_counter()
        self.token = uuid.uuid4().hex[:12]
        nodes = {}
        for item in controls(logs.proc.pid, logs.window_title):
            key = (item.native.element_info.automation_id if sys.platform == "win32"
                   else item.native.get_accessible_id())
            if key in ("logs-refresh", "logs-status", "logs-viewport"):
                assert key not in nodes, "ambiguous log window"
                nodes[key] = item
        self.status = nodes["logs-status"].native
        self.viewport = nodes["logs-viewport"].native
        logs.expected_window = nodes["logs-status"].window
        assert all(n.window == logs.expected_window for n in nodes.values())
        x, y, w, h = nodes["logs-refresh"].bounds
        assert w > 0 and h > 0
        self.point = (x + w // 2, y + h // 2)
        logs.probe = self

    def record(self, event, **fields):
        row = dict(window=self.token, ms=round((time.perf_counter() - self.start) * 1000, 2),
                   event=event, **fields)
        with (self.logs.artifacts / "native-refresh.jsonl").open("a", encoding="utf8") as out:
            print(json.dumps(row, ensure_ascii=False), file=out)

    def click(self):
        import pyautogui
        self.record("click")
        pyautogui.click(*self.point, _pause=False)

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
        if before != live_description(self.status):
            return None
        assert name, "missing native log status name"
        return (*stamp, "Cannot read" in name, pending)

    def expect(self, kind, *, error, number=None, pending=None, newer_than=0):
        deadline = time.perf_counter() + 4
        while time.perf_counter() < deadline:
            result = self.sample(pending is not None)
            if result:
                actual, seq, failed, buffered = result
                if seq > newer_than:
                    self.record("status", kind=actual, seq=seq, error=failed, pending=buffered)
                    if number is not None:
                        assert seq == number, f"missed refresh: expected {number}, observed {actual} {seq}"
                    assert actual == kind, f"expected {kind}, observed {actual}"
                    assert failed == error, "unexpected native read error state"
                    if pending is not None:
                        assert buffered == pending, "unexpected native buffer state"
                    return seq
            time.sleep(0.005)
        raise AssertionError(f"no stable native {kind} completion")

    def fresh_auto(self, error):
        current = self.sample()
        return self.expect("自动读取", error=error, newer_than=current[1] if current else 0)
