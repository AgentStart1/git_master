"""Stable displayed log data may span polls. First completions use LogProbe instead."""
from dataclasses import dataclass
import sys
import time

from accessibility import Control, controls, finish_log_tree, live_description, revision

TITLE = "Git Master · 操作日志"
WINDOWS = sys.platform == "win32"


class InterruptedView(OSError):
    """Only fixed, non-sensitive reasons are safe in the diagnostic stream."""


def identifier(native):
    return (native.element_info.automation_id if WINDOWS else native.get_accessible_id()) or ""


def log_root(pid):
    return next((n for n in controls(pid, TITLE, skip_rows=True)
                 if identifier(n.native) == "logs-window" and min(n.bounds[2:]) > 0), None)


def bind_controls(logs):
    nodes = {}
    for item in controls(logs.proc.pid, TITLE, skip_rows=True):
        assert item.window == logs.expected_window, "different log window during binding"
        key = identifier(item.native)
        if key.startswith("logs-"):
            assert key not in nodes, f"duplicate {key}"
            nodes[key] = item
    required = {"logs-window", "logs-content", "logs-viewport", "logs-status", "logs-select",
                "logs-refresh", "logs-follow", "logs-close", "logs-copy"}
    return nodes if required <= nodes.keys() else None


def bounds(item):
    x, y, w, h = item.live_bounds()
    if min(w, h) <= 0:
        raise InterruptedView("log control has no painted area")
    return dict(x=x, y=y, width=w, height=h)


def name(native):
    if WINDOWS:
        return native.element_info.element.CurrentName
    native.clear_cache()
    return native.name


@dataclass(frozen=True)
class Display:
    path: str
    body: str
    status: str
    viewport: str
    follow: str
    truncated: bool
    copy_enabled: bool


def display(probe, trace):
    """Bracket only the native properties, never wait for a blocked read to finish."""
    before = live_description(probe.status)
    trace.append(before)
    ids = probe.children()
    assert "logs-status" in ids, "lost bound log status"
    if not WINDOWS:
        probe.nodes["logs-copy"].native.clear_cache()
    data = Display(live_description(probe.select),
                   probe.content.element_info.element.GetCurrentPropertyValue(30045)
                   if WINDOWS else live_description(probe.content),
                   name(probe.status), live_description(probe.viewport),
                   name(probe.follow.native), "logs-truncated" in ids,
                   probe.nodes["logs-copy"].enabled)
    after = live_description(probe.status)
    trace.append(after)
    if before != after:
        raise InterruptedView("refresh crossed display properties")
    assert data.status and isinstance(data.body, str)
    assert data.follow in ("暂停跟随", "继续跟随")
    assert data.viewport in ("跟随中", "已暂停", "有待显示的更新")
    if (data.follow == "暂停跟随") != (data.viewport == "跟随中"):
        raise InterruptedView("follow changed during observation")
    return after, data


def children(native):
    if WINDOWS:
        return native.children()
    native.clear_cache()
    return list(native)


def rows(viewport):
    """Only traverse the list subtree, with no cached virtual items."""
    stack = children(viewport)
    while stack:
        native = stack.pop()
        if native is None:
            raise InterruptedView("row removed during enumeration")
        if not WINDOWS:
            native.clear_cache()
        key = identifier(native)
        if not key.startswith("logs-row-"):
            stack.extend(children(native))
            continue
        item = Control("", "", (), False, native)
        yield dict(id=key, text=name(native), description=live_description(native),
                   bounds=bounds(item))


def geometry(probe):
    nodes = probe.nodes
    frame = {}
    for key in ("logs-window", "logs-content", "logs-viewport", "logs-status", "logs-follow",
                "logs-refresh", "logs-copy", "logs-close", "logs-theme-light", "logs-theme-dark"):
        if key in nodes:
            frame[key] = dict(id=key, bounds=bounds(nodes[key]))
    for row in rows(probe.viewport):
        if row["id"] in frame:
            raise InterruptedView("duplicate painted row")
        frame[row["id"]] = row
    if bounds(nodes["logs-viewport"]) != frame["logs-viewport"]["bounds"]:
        raise InterruptedView("viewport moved during measurement")
    return frame


def verify_rows(frame, body):
    # Match the bounded 512-scalar shaping chunks without trusting old row IDs.
    lines = [line[i:i + 512] for line in body.split("\n") for i in range(0, max(1, len(line)), 512)]
    for key, row in frame.items():
        if key.startswith("logs-row-"):
            index = int(key.split("-")[-1])
            if not 0 <= index < len(lines) or row["text"] != lines[index]:
                raise InterruptedView("painted row differs from displayed body")
            if (row["description"] == "日志末尾") != (index == len(lines) - 1):
                raise InterruptedView("inconsistent last row")


def assemble(frame, stamp, data):
    frame["logs-content"]["text"] = data.body
    frame["logs-viewport"]["description"] = data.viewport
    frame["logs-select"] = dict(id="logs-select", description=data.path)
    frame["logs-status"]["text"] = data.status
    frame["logs-follow"]["text"] = data.follow
    frame["logs-copy"]["interactive"] = data.copy_enabled
    if data.truncated:
        frame["logs-truncated"] = dict(id="logs-truncated")
    root = dict(id="logs-root", bounds=frame["logs-window"]["bounds"],
                children=list(frame.values()), state=dict(refresh=stamp, completed=bool(revision(stamp))))
    return finish_log_tree(root, frame)


def stable_view(probe):
    """Accept a later completed poll only if both independently read displays agree."""
    started = time.perf_counter()
    trace = []
    stage = "before"
    assert not probe.closed, "closed log window"
    try:
        first, before = display(probe, trace)
        stage = "geometry"
        frame = geometry(probe)
        stage = "after"
        last, after = display(probe, trace)
        if first != last:
            a, b = revision(first), revision(last)
            if not a or not b or a[0] != b[0] or b[1] <= a[1]:
                raise InterruptedView("incompatible refresh transition")
        if before != after:
            raise InterruptedView("display changed around geometry")
        stage = "rows"
        verify_rows(frame, after.body)
        return assemble(frame, last, after)
    except Exception as error:
        probe.interruptions += 1
        probe.record("discard", stage=stage, stamps=trace,
                     reason=str(error) if isinstance(error, InterruptedView) else type(error).__name__,
                     duration_ms=round((time.perf_counter() - started) * 1000, 2))
        if WINDOWS:
            if getattr(error, "hresult", None) == -2147220991:
                raise InterruptedView("virtual row removed") from error
        elif type(error).__module__.startswith("gi."):
            from gi.repository import GLib
            if isinstance(error, GLib.Error):
                raise InterruptedView("AT-SPI row changed") from error
        raise
    finally:
        probe.last_trace = trace
