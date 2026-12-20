"""Stable displayed log data may span polls. First completions use LogProbe instead."""
from dataclasses import dataclass
import sys
import time

from accessibility import Control, controls, live_description, revision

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


def body_text(native):
    if WINDOWS:
        return native.element_info.element.GetCurrentPropertyValue(30045)
    return live_description(native)


def display(probe, trace, *, paired=False):
    """Bracket only the native properties, never wait for a blocked read to finish."""
    before = live_description(probe.status)
    trace.append(before)
    ids = probe.children()
    assert "logs-status" in ids, "lost bound log status"
    if not WINDOWS:
        probe.nodes["logs-copy"].native.clear_cache()
    data = Display(live_description(probe.select),
                   body_text(probe.content),
                   name(probe.status), live_description(probe.viewport),
                   name(probe.follow.native), "logs-truncated" in ids,
                   probe.nodes["logs-copy"].enabled)
    after = live_description(probe.status)
    trace.append(after)
    if before != after and not paired:
        raise InterruptedView("refresh crossed display properties")
    assert data.status and isinstance(data.body, str)
    assert data.follow in ("暂停跟随", "继续跟随")
    assert data.viewport in ("跟随中", "已暂停", "有待显示的更新")
    if (data.follow == "暂停跟随") != (data.viewport == "跟随中"):
        raise InterruptedView("follow changed during observation")
    return after, data


def children(probe, parent):
    if WINDOWS:
        yield from parent.children()
        return
    # Avoid pyatspi Accessible_getitem's implicit iteration over a changing list.
    def count():
        parent.clear_cache()
        return probe.call("list", "child-count", parent.get_child_count)

    size = count()
    for i in range(size):
        try:
            child = probe.call("list", "child-at-index", lambda: parent.get_child_at_index(i), i)
        except (IndexError, ValueError):
            if count() != size:
                raise InterruptedView("child count changed")
            raise
        if child is None:
            raise InterruptedView("row removed during enumeration")
        yield child
    if count() != size:
        raise InterruptedView("child count changed")


def defunct(native):
    import pyatspi
    native.clear_cache()
    return native.getState().contains(pyatspi.STATE_DEFUNCT)


def row_property(probe, native, api, operation, index=None):
    try:
        return probe.call("row", api, operation, index)
    except InterruptedView:
        raise
    except Exception as error:
        if WINDOWS:
            removed = getattr(error, "hresult", None) == -2147220991
        else:
            # Never treat a missing interface on a live row as transient.
            if not (isinstance(error, (NotImplementedError, ValueError))
                    or type(error).__module__.startswith("gi.")
                    or isinstance(error, AssertionError) and str(error) == "defunct log node"):
                raise
            removed = probe.call("row", "defunct-after-error", lambda: defunct(native), index)
        if removed:
            raise InterruptedView("virtual row removed during property read") from error
        raise


def rows(probe, parent, viewport, compact):
    partial = full = False
    top = viewport["y"]
    bottom = top + viewport["height"]
    for native in children(probe, parent):
        if not WINDOWS and probe.call("row", "defunct", lambda: defunct(native)):
            raise InterruptedView("defunct virtual row")
        key = row_property(probe, native, "id", lambda: identifier(native))
        if not key.startswith("logs-row-"):
            yield from rows(probe, native, viewport, compact)
            continue
        index = int(key.removeprefix("logs-row-"))
        item = Control("", "", (), False, native)
        rect = row_property(probe, native, "component-extents", lambda: bounds(item), index)
        y, end = rect["y"], rect["y"] + rect["height"]
        visible = end > top and y < bottom
        inside = y >= top and end <= bottom
        row = dict(id=key, bounds=rect)
        if not compact or (visible and not partial) or (inside and not full) or index == compact - 1:
            row.update(text=row_property(probe, native, "name", lambda: name(native), index),
                       description=row_property(probe, native, "description",
                                                lambda: live_description(native), index))
        partial |= visible
        full |= inside
        yield row


def layout(probe, viewport, compact):
    result = list(rows(probe, probe.viewport, viewport, compact))
    if not result:
        raise InterruptedView("no virtual rows")
    for previous, current in zip(result, result[1:]):
        if int(current["id"].removeprefix("logs-row-")) != int(previous["id"].removeprefix("logs-row-")) + 1:
            raise InterruptedView("virtual rows missing or out of order")
        rect = previous["bounds"]
        if rect["y"] + rect["height"] > current["bounds"]["y"]:
            raise InterruptedView("overlapping virtual rows")
    return result


def geometry(probe, compact=0):
    frame = {}
    key = "logs-viewport"
    frame[key] = dict(id=key, bounds=probe.call("control", key, lambda: bounds(probe.nodes[key])))
    viewport = frame["logs-viewport"]["bounds"]
    first = layout(probe, viewport, compact)
    if first != layout(probe, viewport, compact):
        raise InterruptedView("virtual rows changed during measurement")
    if probe.call("control", "viewport-after", lambda: bounds(probe.nodes["logs-viewport"])) != viewport:
        raise InterruptedView("viewport moved during measurement")
    for row in first:
        if "text" in row:
            frame[row["id"]] = row
    frame["logs-viewport"]["painted_rows"] = len(first)
    return frame


def chunks(body):
    # Match the bounded 512-scalar shaping chunks without trusting old row IDs.
    return [line[i:i + 512] for line in body.split("\n") for i in range(0, max(1, len(line)), 512)]


def verify_rows(frame, lines):
    for key, row in frame.items():
        if key.startswith("logs-row-"):
            index = int(key.split("-")[-1])
            if not 0 <= index < len(lines) or row["text"] != lines[index]:
                raise InterruptedView("painted row differs from displayed body")
            if (row["description"] == "日志末尾") != (index == len(lines) - 1):
                raise InterruptedView("inconsistent last row")


@dataclass(frozen=True)
class WindowSample:
    identity: object
    root: dict
    scale: float
    controls: dict


def window_sample(probe, keys):
    root = log_root(probe.logs.proc.pid)
    if root is None:
        raise InterruptedView("missing log root")
    assert root.window == probe.window, "live log window changed"
    rects = {key: probe.logs.control_bounds(key) for key in keys}
    return WindowSample(root.window, bounds(root), probe.logs.scale(), rects)


@dataclass
class View:
    data: Display
    refresh: str
    completed: bool
    scale: float
    window: WindowSample | None = None
    viewport: dict | None = None
    anchor: dict | None = None
    top: dict | None = None
    end: dict | None = None
    display_rows: int | None = None
    painted_rows: int | None = None

    @property
    def pending(self):
        return self.data.viewport == "有待显示的更新"

    @property
    def following(self):
        return self.data.viewport == "跟随中"

    @property
    def refresh_error(self):
        return self.data.status if "Cannot read" in self.data.status else None

    def measure(self, frame, lines):
        verify_rows(frame, lines)
        viewport = frame["logs-viewport"]
        self.viewport = viewport["bounds"]
        self.display_rows = len(lines)
        top = self.viewport["y"]
        bottom = top + self.viewport["height"]
        self.painted_rows = viewport["painted_rows"]
        for key, row in frame.items():
            if not key.startswith("logs-row-"):
                continue
            rect = row["bounds"]
            y, end = rect["y"], rect["y"] + rect["height"]
            if row["description"] == "日志末尾":
                self.end = row
            if self.top is None and end > top and y < bottom:
                self.top = row
            if self.anchor is None and y >= top and end <= bottom:
                self.anchor = row


def stable_view(probe, *, marker=None, published=False, settling=False, paint=False, keys=()):
    """Accept a later completed poll only if both independently read displays agree."""
    started = time.perf_counter()
    trace = []
    stage = "before"
    probe.check_window()
    try:
        if paint:
            window = probe.call(stage, "window", lambda: window_sample(probe, keys))
        first, before = probe.call(stage, "display", lambda: display(probe, trace, paired=settling))
        if marker is not None:
            if published and revision(first):
                assert "Cannot read" not in before.status, "native read error before publication"
            if not before.path or marker not in before.body or (published and not revision(first)):
                return None
        if not paint:
            assert not settling
            probe.check_window()
            return View(before, first, bool(revision(first)), probe.logs.scale())
        stage = "geometry"
        lines = chunks(before.body)
        frame = geometry(probe, len(lines) if settling else 0)
        stage = "after"
        last, after = probe.call(stage, "display", lambda: display(probe, trace, paired=settling))
        # Settling measures only the paused display. Never infer a completion
        # from it. Exact read assertions use LogProbe's separate strict bracket.
        if len(set(trace)) > 1:
            stamps = [revision(value) for value in trace
                      if not (settling and value == "正在自动读取")]
            if (any(not stamp or stamp[0] != "自动读取" for stamp in stamps)
                    or any(a[1] > b[1] for a, b in zip(stamps, stamps[1:]))):
                raise InterruptedView("incompatible refresh transition")
        if before != after:
            raise InterruptedView("display changed around geometry")
        stage = "rows"
        probe.check_window()
        if probe.call(stage, "window", lambda: window_sample(probe, keys)) != window:
            raise InterruptedView("window changed during measurement")
        view = View(after, last, not settling and bool(revision(last)), window.scale, window)
        view.measure(frame, lines)
        return view
    except Exception as error:
        probe.interruptions += 1
        probe.record("discard", stage=stage, stamps=trace,
                     reason=str(error) if isinstance(error, InterruptedView) else type(error).__name__,
                     duration_ms=round((time.perf_counter() - started) * 1000, 2))
        raise
    finally:
        probe.last_trace = trace
