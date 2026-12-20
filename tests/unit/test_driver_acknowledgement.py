"""Mutation checks: swallowing an input must not pass on an old success/error."""
import sys
from types import SimpleNamespace
import pytest
from driver import App, status


def snapshot(message, revision=7, busy=False, prompt=False):
    return {"state": {"status_revision": revision, "busy": busy}, "children": [
        {"id": "status-message", "text": message},
        *([{"id": "confirmation"}] if prompt else []),
    ]}


def observed_app(tree):
    app = App.__new__(App)
    app.tree = lambda: tree
    app.point = lambda node_id: (1, 1)
    def wait(predicate, description=""):
        value = app.tree()
        assert predicate(value), description
        return value
    app.wait = wait
    return app


@pytest.mark.parametrize("message", ["Git operation complete", "Git operation failed: index locked"])
def test_swallowed_operation_click_cannot_reuse_previous_status(monkeypatch, message):
    app = observed_app(snapshot(message))
    monkeypatch.setitem(sys.modules, "pyautogui", SimpleNamespace(click=lambda *a, **k: None))
    with pytest.raises(AssertionError, match="new operation completion"):
        app.click("stash-save")


@pytest.mark.parametrize("accept", [True, False])
def test_confirmation_disappearing_without_operation_does_not_pass(accept):
    app = observed_app(snapshot("Git operation failed: earlier failure", prompt=True))
    app.click = lambda node_id: setattr(app, "tree", lambda: snapshot("Git operation failed: earlier failure"))
    with pytest.raises(AssertionError, match="new operation completion"):
        app.prompt(accept)


def test_new_status_while_busy_is_not_completion():
    app = observed_app(snapshot("Running", revision=8, busy=True))
    with pytest.raises(AssertionError):
        app.wait_completion(7)


def test_new_idle_status_is_completion_and_path_cannot_supply_error():
    tree = snapshot("Git operation complete", revision=8)
    tree["children"].append({"text": "/test_failed/failed/repository"})
    app = observed_app(tree)
    assert app.wait_completion(7) is tree
    assert "failed" not in status(tree)


def test_linux_window_selection_matches_utf8_title_after_pid_search(monkeypatch):
    app = App.__new__(App)
    app.proc = SimpleNamespace(pid=123)
    app.window_title = "Git Master · 操作日志"
    calls = []

    def xdo(command, **kwargs):
        calls.append(command)
        args = command[1:]
        if args[0] == "search":
            assert args == ["search", "--onlyvisible", "--pid", "123"]
            return "10\n20\n"
        if args[0] == "getwindowname":
            return "Git Master\n" if args[1] == "10" else app.window_title + "\n"
        if args[0] == "getwindowgeometry":
            return "X=0\nY=0\nWIDTH=1440\nHEIGHT=1024\n"
        return ""

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr("subprocess.check_output", xdo)
    assert app.window_geometry() == (0, 0, 1440, 1024)
    assert app.window == "20"
    assert ["xdotool", "windowfocus", "20"] in calls


@pytest.mark.parametrize("action", ["fetch-all-btn", "switch-all-main-btn"])
def test_empty_workspace_menu_action_waits_for_its_dismissal(monkeypatch, action):
    app = App.__new__(App)
    opened = {"state": {}, "children": [{"id": action, "bounds": {"x": 1}}]}
    closed = {"state": {}, "children": [{"id": action}]}
    frames = [opened]
    app.tree = lambda: frames.pop(0) if len(frames) > 1 else frames[0]
    app.point = lambda node_id: (1, 1)

    def click(*args, **kwargs):
        # Native input returns before GPUI paints the menu dismissal.
        frames[:] = [opened, opened, closed]

    def wait(predicate, description=""):
        for _ in range(3):
            tree = app.tree()
            if predicate(tree):
                return tree
        raise AssertionError(description)

    app.wait = wait
    monkeypatch.setitem(sys.modules, "pyautogui", SimpleNamespace(click=click))
    app.click(action)
    assert not app.node(action).get("bounds"), "next action must observe a closed menu"


@pytest.mark.parametrize("origin", [(0, 0), (80, 120), (80, 88), (-400, 100)])
@pytest.mark.parametrize("key", ["logs-refresh", "logs-follow"])
def test_live_desktop_bounds_move_once_with_window(monkeypatch, origin, key):
    from log_probe import LogProbe

    app = App.__new__(App)
    button = {"interactive": True, "id": key}
    app.wait = lambda predicate, description: button
    probe = LogProbe.__new__(LogProbe)
    probe.logs = app
    probe.closed = False
    probe.record = lambda event, **fields: None
    clicks = []
    monkeypatch.setitem(sys.modules, "pyautogui", SimpleNamespace(
        click=lambda *point, **kwargs: clicks.append(point)))
    target = SimpleNamespace(enabled=True, can_activate=True,
                             live_bounds=lambda: tuple(button["bounds"].values()))
    probe.refresh, probe.follow = (target, None) if key == "logs-refresh" else (None, target)
    app.probe = probe
    app.expected_window = target.window = "current"
    target.native = SimpleNamespace(clear_cache=lambda: None)
    probe.nodes = {key: target}
    app.tree = lambda: pytest.fail("point or click requested a full tree")
    for x, y in (origin, (origin[0] + 45, origin[1] - 25)):
        app.window_geometry = lambda: (x, y, 400, 320)
        button["bounds"] = dict(x=x + 40, y=y + 10, width=60, height=28)
        assert app.point(key) == (x + 70, y + 24)
        (probe.click if (x, y) == origin else app.click)(key)
        assert clicks[-1] == (x + 70, y + 24)
    assert len(clicks) == 2


def test_rounded_pointer_cannot_leave_client():
    app = App.__new__(App)
    app.window_geometry = lambda: (40, 30, 100, 90)
    with pytest.raises(AssertionError, match="outside viewport"):
        app.screen_point("edge", (139, 30, 1, 10))


@pytest.mark.parametrize("first", ["fetch-all-btn", "switch-all-main-btn"])
def test_batch_menu_waits_for_both_items_below_the_popup(first):
    from test_navigation_gaps import BATCH, batch_ready

    def item(key):
        return dict(id=key, bounds={"width": 32})

    seen = []
    def ready(tree):
        return batch_ready(tree, lambda opened, keys: seen.append((opened, keys)))

    assert not ready({})
    popup = item("workspace-menu-popup")
    assert not ready(popup)
    popup["children"] = [item(first)]
    assert not ready(dict(children=[popup, *map(item, BATCH)]))
    assert seen == [(False, []), (True, []), (True, [first])]
    popup["children"] = list(map(item, BATCH))
    assert ready(popup)
    popup["children"][0]["bounds"] = None
    assert not ready(popup)
