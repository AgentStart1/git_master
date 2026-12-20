"""Controlled refreshes around native observations, without wall-clock sleeps."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

import log_view
import test_logs as logs


def stamp(number):
    return f"自动读取 00:00:01.000 · 第 {number} 次"


DISPLAY = log_view.Display("daily.log", "row", "跟随已暂停", "已暂停", "继续跟随", True, True)


def frame():
    keys = ("logs-window", "logs-content", "logs-viewport", "logs-status", "logs-follow",
            "logs-copy", "logs-row-0")
    nodes = {key: dict(id=key, bounds=dict(x=5, y=10, width=200, height=30)) for key in keys}
    nodes["logs-row-0"].update(text="row", description="日志末尾")
    nodes["logs-viewport"]["painted_rows"] = 1
    return nodes


def observer(monkeypatch, samples):
    events = []
    probe = SimpleNamespace(closed=False, interruptions=0, events=events,
                            call=lambda stage, api, op, index=None: op(),
                            record=lambda kind, **data: events.append((kind, data)))
    def check():
        assert not probe.closed, "closed"
    probe.check_window = check
    probe.window = 1
    probe.logs = SimpleNamespace(scale=lambda: 1, proc=SimpleNamespace(pid=6))
    root = SimpleNamespace(window=1, live_bounds=lambda: (0, 0, 400, 300))
    monkeypatch.setattr(log_view, "log_root", lambda _: root)
    readings = iter(samples)

    def display(_, trace, *, paired):
        refresh, data = next(readings)
        trace.extend([refresh, refresh])
        return refresh, data

    monkeypatch.setattr(log_view, "display", display)
    monkeypatch.setattr(log_view, "geometry", lambda _, count: frame())
    return probe


def test_three_crossings_keep_the_same_painted_display(monkeypatch):
    probe = observer(monkeypatch, [(stamp(i), DISPLAY) for i in (1, 2, 2, 3, 3, 4)])
    for i in (2, 3, 4):
        tree = log_view.stable_view(probe, paint=True)
        assert tree.refresh == stamp(i)
        assert tree.data.truncated
        assert logs.anchor(tree) == (0, "row", 10)
    assert probe.interruptions == 0
    probe.closed = True
    with pytest.raises(AssertionError, match="closed"):
        log_view.stable_view(probe, paint=True)


@pytest.mark.parametrize("change", [
    dict(body="changed"), dict(path="other.log"), dict(status="Cannot read"),
    dict(viewport="有待显示的更新"), dict(follow="暂停跟随"), dict(truncated=False),
    dict(copy_enabled=False),
])
def test_no_blending_displays(monkeypatch, change):
    probe = observer(monkeypatch, [(stamp(1), DISPLAY), (stamp(2), replace(DISPLAY, **change))])
    with pytest.raises(OSError, match="display changed"):
        log_view.stable_view(probe, paint=True)
    assert probe.interruptions == 1
    event, = probe.events
    assert event[1]["stamps"] == [stamp(1)] * 2 + [stamp(2)] * 2
    assert "daily.log" not in str(event)


def test_blocked_view_does_not_require_completion(monkeypatch):
    loading = ("正在自动读取", replace(DISPLAY, path=""))
    probe = observer(monkeypatch, [loading, loading, loading, (stamp(2), DISPLAY)])
    view = log_view.stable_view(probe, paint=True)
    assert not view.data.path and not view.completed
    with pytest.raises(OSError, match="incompatible"):
        log_view.stable_view(probe, paint=True)


@pytest.mark.parametrize("windows", [True, False])
def test_live_properties_do_not_mix_before_and_after_refresh(monkeypatch, windows):
    monkeypatch.setattr(log_view, "WINDOWS", windows)
    current = iter([stamp(1), stamp(2), stamp(2), stamp(2)])

    def native(value):
        element = SimpleNamespace(CurrentName=value, GetCurrentPropertyValue=lambda _: value)
        return SimpleNamespace(name=value, clear_cache=lambda: None,
                               element_info=SimpleNamespace(element=element))

    probe = SimpleNamespace(status=native(DISPLAY.status), select=native(DISPLAY.path),
                            content=native(DISPLAY.body), viewport=native(DISPLAY.viewport),
                            follow=SimpleNamespace(native=native(DISPLAY.follow)),
                            nodes={"logs-copy": SimpleNamespace(native=native("copy"), enabled=True)},
                            children=lambda: {"logs-status", "logs-truncated"})
    monkeypatch.setattr(log_view, "live_description",
                        lambda n: next(current) if n is probe.status else n.name)
    with pytest.raises(OSError, match="crossed"):
        log_view.display(probe, [])
    assert log_view.display(probe, []) == (stamp(2), DISPLAY)


@pytest.mark.parametrize("gap", ["follow", "end", "missing", "interrupt", "body", "position"])
def test_anchor_requires_continuous_two_seconds(monkeypatch, gap):
    probe = SimpleNamespace(interruptions=0)
    now = 0
    monkeypatch.setattr(logs.time, "monotonic", lambda: now)

    def wait(predicate, _, *, settling):
        assert settling
        nonlocal now
        results = []
        for i, now in enumerate([0, 1.9, 2.1, 4.0, 4.2]):
            sample = frame()
            sample["logs-row-0"]["description"] = ""
            tree = log_view.View(DISPLAY, stamp(i + 1), False, 1)
            tree.measure(sample, ["row", "next"])
            if i == 1:
                if gap == "interrupt":
                    probe.interruptions += 1
                    continue
                if gap == "follow":
                    tree.data = replace(DISPLAY, viewport="跟随中")
                if gap == "end":
                    tree.end = tree.anchor
                if gap == "missing":
                    tree.anchor = None
                if gap == "body":
                    tree.data = replace(DISPLAY, body="another display")
                if gap == "position":
                    tree.anchor["bounds"]["y"] += 1
            results.append(predicate(tree))
        assert results == [False] * (len(results) - 1) + [True]

    logs.settled_paused_scroll(SimpleNamespace(probe=probe, paint=wait))

def test_stale_rows_cannot_be_used_for_current_display():
    with pytest.raises(OSError, match="painted row"):
        log_view.verify_rows(frame(), ["replacement"])
    with pytest.raises(OSError, match="last row"):
        log_view.verify_rows(frame(), ["row", "next"])


def test_root_and_binding_skip_rows_and_reject_a_replacement(monkeypatch):
    native = SimpleNamespace(element_info=SimpleNamespace(automation_id="logs-window"),
                             get_accessible_id=lambda: "logs-window")
    root = SimpleNamespace(native=native, bounds=(10, 20, 300, 400), window=1)

    def controls(pid, title, *, skip_rows):
        assert pid == 6 and title == log_view.TITLE and skip_rows
        yield root

    monkeypatch.setattr(log_view, "controls", controls)
    assert log_view.log_root(6) is root
    logs_window = SimpleNamespace(expected_window=2, proc=SimpleNamespace(pid=6))
    with pytest.raises(AssertionError, match="different log window"):
        log_view.bind_controls(logs_window)


def test_publication_does_not_enumerate_old_rows(monkeypatch):
    probe = observer(monkeypatch, [(stamp(1), DISPLAY)])
    monkeypatch.setattr(log_view, "geometry", lambda *_: pytest.fail("premature list read"))
    assert log_view.stable_view(probe, marker="replacement", published=True) is None
    probe = observer(monkeypatch, [(stamp(1), DISPLAY)])
    monkeypatch.setattr(log_view, "geometry", lambda *_: pytest.fail("publication read geometry"))
    view = log_view.stable_view(probe, marker="row", published=True)
    assert view.completed and view.data == DISPLAY and view.viewport is None


def test_settling_does_not_claim_a_completion(monkeypatch):
    probe = observer(monkeypatch, [("正在自动读取", DISPLAY), (stamp(3), DISPLAY)])
    tree = log_view.stable_view(probe, settling=True, paint=True)
    assert logs.anchor(tree) == (0, "row", 10)
    assert not tree.completed


def measured(index, y, text):
    return dict(id=f"logs-row-{index}", bounds=dict(y=y, height=20), text=text, description="")


@pytest.mark.parametrize("mutation", ["overlap", "reverse", "missing", "move", "rename", "withdraw"])
def test_reject_layout_change_even_with_fixed_viewport_and_body(monkeypatch, mutation):
    first = [measured(0, 0, "a"), measured(1, 20, "b")]
    second = [measured(0, 0, "a"), measured(1, 20, "b")]
    if mutation == "overlap":
        first[1]["bounds"]["y"] = 0
        second = first
    elif mutation == "reverse":
        second.reverse()
    elif mutation == "missing":
        second[1]["id"] = "logs-row-2"
    elif mutation == "move":
        second[1]["bounds"]["y"] += 1
    elif mutation == "rename":
        second[0]["text"] = "other"
    else:
        second.pop()
    frames = iter([first, second])
    monkeypatch.setattr(log_view, "rows", lambda *_: iter(next(frames)))
    probe = SimpleNamespace(nodes={"logs-viewport": SimpleNamespace(live_bounds=lambda: (0, 0, 40, 40))},
                            viewport=object(), call=lambda stage, api, op, index=None: op())
    with pytest.raises(log_view.InterruptedView):
        log_view.geometry(probe)


@pytest.mark.parametrize("removed", [False, True])
@pytest.mark.parametrize("failure", [NotImplementedError, ValueError, RuntimeError])
def test_only_confirmed_removal_can_interrupt_a_native_property(monkeypatch, removed, failure):
    monkeypatch.setattr(log_view, "WINDOWS", False)
    monkeypatch.setattr(log_view, "defunct", lambda _: removed)
    probe = SimpleNamespace(call=lambda stage, api, op, index=None: op())

    def fail():
        raise failure("native call")

    expected = log_view.InterruptedView if removed and failure is not RuntimeError else failure
    with pytest.raises(expected):
        log_view.row_property(probe, object(), "component-extents", fail)


def test_atspi_withdrawal_discards_frame_and_reacquires_both_lists(monkeypatch):
    monkeypatch.setattr(log_view, "WINDOWS", False)
    real_geometry = log_view.geometry
    probe = observer(monkeypatch, [(stamp(1), DISPLAY)] * 3)
    calls = []

    def acquire(index):
        row = SimpleNamespace(clear_cache=lambda: None, get_accessible_id=lambda: "logs-row-0",
                              name="row", live_bounds=lambda: (0, 0, 10, 20))
        calls.append(row)
        return row

    parent = SimpleNamespace(clear_cache=lambda: None, get_child_count=lambda: 1,
                             get_child_at_index=acquire, live_bounds=lambda: (0, 0, 10, 20))
    probe.viewport = parent
    probe.nodes = {key: parent for key in frame() if not key.startswith("logs-row-")}
    monkeypatch.setattr(log_view, "defunct", lambda _: False)
    monkeypatch.setattr(log_view.Control, "live_bounds", lambda self: self.native.live_bounds())

    def description(native):
        if len(calls) == 1:
            monkeypatch.setattr(log_view, "defunct", lambda n: n is native)
            raise AssertionError("defunct log node")
        return "日志末尾"

    monkeypatch.setattr(log_view, "live_description", description)
    # Use the real geometry path with only the native adapters replaced.
    monkeypatch.setattr(log_view, "geometry", real_geometry)
    with pytest.raises(log_view.InterruptedView, match="removed"):
        log_view.stable_view(probe, paint=True)
    assert probe.interruptions == 1 and probe.events[0][1]["stage"] == "geometry"
    tree = log_view.stable_view(probe, paint=True)
    assert logs.end_visible(tree)
    assert len({id(n) for n in calls}) == 3


@pytest.mark.parametrize("change", ["size", "move", "identity", "dpi"])
def test_root_brackets_paint_even_when_rows_are_unchanged(monkeypatch, change):
    probe = observer(monkeypatch, [(stamp(1), DISPLAY)] * 2)
    new = (0, 46, 1375, 812)
    old = (0, 46, 813, 625) if change == "size" else (8, 46, 1375, 812) if change == "move" else new
    roots = iter([SimpleNamespace(window=1, live_bounds=lambda: old),
                  SimpleNamespace(window=2 if change == "identity" else 1, live_bounds=lambda: new)])
    monkeypatch.setattr(log_view, "log_root", lambda _: next(roots))
    scales = iter([1 if change == "dpi" else 1.25, 1.25])
    probe.logs.scale = lambda: next(scales)
    with pytest.raises(AssertionError if change == "identity" else log_view.InterruptedView,
                       match="window changed"):
        log_view.stable_view(probe, paint=True)
    assert probe.interruptions == 1


def test_resize_cannot_pair_old_rows_with_later_root():
    from test_log_geometry import resize
    from test_logs import tail_visible
    old = SimpleNamespace(viewport=dict(x=20, y=438, width=780, height=130),
                          end=dict(bounds=dict(y=312, height=256)), scale=1.25,
                          window=SimpleNamespace(root=dict(x=0, y=46, width=813, height=625)))
    assert tail_visible(old)

    def paint(predicate, *args, **kwargs):
        assert not predicate(old)
        return replace_window

    replace_window = SimpleNamespace(viewport=dict(x=20, y=377, width=1300, height=377),
                                     end=dict(bounds=dict(y=595, height=160)), scale=1.25,
                                     window=SimpleNamespace(root=dict(x=0, y=46, width=1375, height=812)))
    logs = SimpleNamespace(resize_client=lambda *_: None, paint=paint, scale=lambda: 1.25,
                           control_bounds=lambda _: replace_window.window.root)
    assert not tail_visible(resize(logs, 1100, 650))
