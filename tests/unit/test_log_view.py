"""Controlled refreshes around native observations, without wall-clock sleeps."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from driver import find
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
    return nodes


def observer(monkeypatch, samples):
    events = []
    probe = SimpleNamespace(closed=False, interruptions=0, events=events,
                            record=lambda kind, **data: events.append((kind, data)))
    readings = iter(samples)

    def display(_, trace):
        refresh, data = next(readings)
        trace.extend([refresh, refresh])
        return refresh, data

    monkeypatch.setattr(log_view, "display", display)
    monkeypatch.setattr(log_view, "geometry", lambda _: frame())
    return probe


def test_three_crossings_keep_the_same_painted_display(monkeypatch):
    probe = observer(monkeypatch, [(stamp(i), DISPLAY) for i in (1, 2, 2, 3, 3, 4)])
    for i in (2, 3, 4):
        tree = log_view.stable_view(probe)
        assert logs.log_state(tree)["refresh"] == stamp(i)
        assert logs.log_state(tree)["truncated"]
        assert logs.anchor(tree) == (0, "row", 10)
    assert probe.interruptions == 0
    probe.closed = True
    with pytest.raises(AssertionError, match="closed"):
        log_view.stable_view(probe)


@pytest.mark.parametrize("change", [
    dict(body="changed"), dict(path="other.log"), dict(status="Cannot read"),
    dict(viewport="有待显示的更新"), dict(follow="暂停跟随"), dict(truncated=False),
    dict(copy_enabled=False),
])
def test_no_blending_displays(monkeypatch, change):
    probe = observer(monkeypatch, [(stamp(1), DISPLAY), (stamp(2), replace(DISPLAY, **change))])
    with pytest.raises(OSError, match="display changed"):
        log_view.stable_view(probe)
    assert probe.interruptions == 1
    event, = probe.events
    assert event[1]["stamps"] == [stamp(1)] * 2 + [stamp(2)] * 2
    assert "daily.log" not in str(event)


def test_blocked_view_does_not_require_completion(monkeypatch):
    loading = ("正在自动读取", replace(DISPLAY, path=""))
    probe = observer(monkeypatch, [loading, loading, loading, (stamp(2), DISPLAY)])
    state = logs.log_state(log_view.stable_view(probe))
    assert state["phase"] == "loading" and not state["completed"]
    with pytest.raises(OSError, match="incompatible"):
        log_view.stable_view(probe)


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

    def wait(predicate, _):
        nonlocal now
        results = []
        for i, now in enumerate([0, 1.9, 2.1, 4.0, 4.2]):
            sample = frame()
            sample["logs-row-0"]["description"] = ""
            tree = log_view.assemble(sample, stamp(i + 1), DISPLAY)
            if i == 1:
                if gap == "interrupt":
                    probe.interruptions += 1
                    continue
                if gap == "follow":
                    logs.log_state(tree)["following"] = True
                if gap == "end":
                    tree["children"].append(dict(find(tree, "logs-row-0"), id="logs-end"))
                if gap == "missing":
                    find(tree, "logs-visible-anchor")["id"] = "absent"
                if gap == "body":
                    find(tree, "logs-content")["text"] = "another display"
                if gap == "position":
                    find(tree, "logs-visible-anchor")["bounds"]["y"] += 1
            results.append(predicate(tree))
        assert results == [False] * (len(results) - 1) + [True]

    logs.settled_paused_scroll(SimpleNamespace(probe=probe, wait=wait))

def test_stale_rows_cannot_be_used_for_current_display():
    with pytest.raises(OSError, match="painted row"):
        log_view.verify_rows(frame(), "replacement")
    with pytest.raises(OSError, match="last row"):
        log_view.verify_rows(frame(), "row\nnext")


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
