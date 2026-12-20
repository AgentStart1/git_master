"""Native resize and wheel input against the list's actual clipped viewport."""
import ctypes
import subprocess
import sys
import uuid
import pytest
from driver import find
from test_logs import (setup, open_logs, ready, log_path, log_state,
                       scroll_up_and_pause, settled_paused_scroll, anchor, assert_same_anchor, end_visible)
from test_task_status import screenshot


def resize(logs, width, height):
    x, y, physical_width, physical_height = logs.window_geometry()
    root = find(logs.tree(), "logs-root")["bounds"]
    scale = logs.scale()
    if sys.platform == "win32":
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        rectangle = wintypes.RECT()
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        assert user32.GetWindowRect(logs.window, ctypes.byref(rectangle))
        frame_width = rectangle.right - rectangle.left - physical_width
        frame_height = rectangle.bottom - rectangle.top - physical_height
        assert user32.SetWindowPos(logs.window, 0, 0, 0,
            round(width * scale) + frame_width, round(height * scale) + frame_height, 0x0002 | 0x0004)
    else:
        subprocess.run(["xdotool", "windowsize", str(logs.window),
            str(round(width * scale)), str(round(height * scale))], check=True, timeout=3)
    tree = logs.wait(lambda t: abs(find(t, "logs-root")["bounds"]["width"] - width * scale) <= 1 and
        abs(find(t, "logs-root")["bounds"]["height"] - height * scale) <= 1, "native client size painted")
    viewport = find(tree, "logs-viewport")["bounds"]
    root = find(tree, "logs-root")["bounds"]
    for axis, size in (("x", "width"), ("y", "height")):
        assert 0 < viewport[size] <= root[size]
        assert root[axis] <= viewport[axis] <= root[axis] + root[size] - viewport[size] + 1
    return tree


def tail_visible(tree):
    viewport, tail = find(tree, "logs-viewport"), find(tree, "logs-end")
    if not viewport or not tail or not tail.get("bounds"):
        return False
    a, b = viewport["bounds"], tail["bounds"]
    return b["height"] > 0 and a["y"] < b["y"] + b["height"] <= a["y"] + a["height"] + 1


def top(tree):
    row = find(tree, "logs-top-row")
    assert row and row.get("bounds"), "a real partially visible row must be painted"
    viewport = find(tree, "logs-viewport")["bounds"]
    bounds = row["bounds"]
    fraction = max(0, viewport["y"] - bounds["y"]) / bounds["height"]
    return row["state"]["index"], row["text"], fraction, bounds["height"]


@pytest.mark.p1
def test_small_downward_scroll_after_pausing_initial_read_does_not_follow(
        app_factory, isolated_git):
    app, _ = setup(app_factory, isolated_git)
    paths = [path for path in (app.artifacts / "state" / "GitMaster" / "logs").glob("operations-*.log")
        if f"pid={app.proc.pid} Application started" in path.read_text(encoding="utf-8")]
    assert len(paths) == 1
    marker = uuid.uuid4().hex
    data = "".join(f"START_{marker}_{i}\n" for i in range(1600))
    paths[0].write_text(data, encoding="utf-8")
    from file_lease import hold_open
    with hold_open(paths[0]) as entered:
        logs = open_logs(app)
        entered()
        logs.click("logs-follow")
        logs.wait(lambda t: not log_state(t)["following"], "pause initial read")
    tree = ready(logs, f"START_{marker}_1599")
    assert not log_state(tree)["following"] and top(tree)[0] < 5
    before = top(tree)
    logs.scroll("logs-content", -8)
    tree = logs.wait(lambda t: top(t) != before and top(t)[0] > 0, "small downward input painted near start")
    assert top(tree)[0] < 100
    assert not tail_visible(tree)
    assert not log_state(tree)["following"], "measured-area bottom is not the end of the log"
    # Verify that polling continues while the user is paused.
    from file_lease import hold_open
    with hold_open(paths[0]) as entered:
        entered()
    logs.wait(lambda t: not log_state(t)["following"], "still paused")
    tree = settled_paused_scroll(logs, position=top)
    assert not log_state(tree)["following"] and top(tree)[0] < 100


@pytest.mark.p1
def test_paused_wrapped_row_keeps_reading_fraction_across_width_changes(
        app_factory, isolated_git):
    app, _ = setup(app_factory, isolated_git)
    logs = open_logs(app)
    path = log_path(app, ready(logs, "Application started"))
    marker = uuid.uuid4().hex
    path.write_text("".join(f"ROW_{marker}_{i:04}: " + "word " * 90 + "\n" for i in range(40)), encoding="utf-8")
    ready(logs, f"ROW_{marker}_0039")
    resize(logs, 600, 650)
    logs.wait(tail_visible, "narrow long rows followed")
    tree = scroll_up_and_pause(logs, 30, position=top)
    for _ in range(20):
        if top(tree)[0] < 30:
            break
        tree = scroll_up_and_pause(logs, 100, position=top)
    assert top(tree)[0] < 30, "resize must happen far from tail clamping"
    for _ in range(10):
        if top(tree)[2] >= 0.65:
            break
        logs.scroll("logs-content", -1)
        tree = settled_paused_scroll(logs, position=top)
    original = top(tree)
    assert original[2] >= 0.65, "test must start inside a wrapped row"
    from file_lease import hold_open
    with hold_open(path) as entered:
        entered()
        for width, height in [(1100, 650), (600, 650), (850, 450)]:
            tree = resize(logs, width, height)
            current = top(tree)
            assert not log_state(tree)["following"]
            assert current[:2] == original[:2], "resizing must not skip the row being read"
            assert abs(current[2] - original[2]) <= 19.2 / current[3] + 0.03
            if width == 1100:
                assert current[3] < original[3], "the original wrapped row must actually reflow"
    screenshot(logs, "paused-wide-wrapped-row.png")


@pytest.mark.p1
def test_following_resizes_keep_the_actual_tail_visible_without_new_reads(
        app_factory, isolated_git):
    app, _ = setup(app_factory, isolated_git)
    logs = open_logs(app)
    path = log_path(app, ready(logs, "Application started"))
    marker = "WRAPPED_TAIL_" + uuid.uuid4().hex
    path.write_text("".join(f"line {i}: {'word ' * 80}\n" for i in range(350)) + "word " * 90 + marker + "\n", encoding="utf-8")
    ready(logs, marker)
    logs.wait(tail_visible, "long final entry initially followed")
    from file_lease import hold_open
    with hold_open(path) as entered:
        entered()
        for width, height in [(650, 500), (1100, 650), (750, 500), (1000, 700)]:
            tree = resize(logs, width, height)
            assert log_state(tree)["following"]
            assert tail_visible(tree), "the resized paint must include the real final wrapped row"
            if width == 650:
                assert find(tree, "logs-end")["bounds"]["height"] > find(tree, "logs-viewport")["bounds"]["height"], "test must cover an entry taller than the viewport"
                screenshot(logs, "following-tall-final-row.png")
    screenshot(logs, "following-resize.png")


@pytest.mark.p1
def test_rapid_wheel_reversals_keep_last_upward_intent_and_buffered_position(
        app_factory, isolated_git):
    import pyautogui
    app, _ = setup(app_factory, isolated_git)
    logs = open_logs(app)
    path = log_path(app, ready(logs, "Application started"))
    marker = uuid.uuid4().hex
    original = "".join(f"BURST_{marker}_{i}: {'word ' * 35}\n" for i in range(300))
    path.write_text(original, encoding="utf-8")
    ready(logs, f"BURST_{marker}_299")
    logs.wait(tail_visible, "initial burst tail followed")
    from file_lease import hold_open
    latest = "AFTER_BURST_" + marker
    with hold_open(path) as entered:
        entered()
        pyautogui.moveTo(*logs.point("logs-content", (0.8, 0.7), scroll=True))
        old_pause = pyautogui.PAUSE
        try:
            pyautogui.PAUSE = 0
            for steps in (-3, 20, -3, 20):
                pyautogui.scroll(steps * 120 if sys.platform == "win32" else steps)
        finally:
            pyautogui.PAUSE = old_pause
        tree = settled_paused_scroll(logs)
        position = anchor(tree)
        content = find(tree, "logs-content")["text"]
    path.write_text(original + latest + "\n", encoding="utf-8")
    def unchanged(t):
        assert not log_state(t)["following"]
        assert find(t, "logs-content")["text"] == content
        assert_same_anchor(t, position)
        return log_state(t)["pending"]
    logs.wait(unchanged, "rapid-scroll intent survives buffered read publication")
    for _ in range(30):
        logs.scroll("logs-content", -100)
        tree = logs.tree()
        if log_state(tree)["following"]:
            break
    ready(logs, latest)
    logs.wait(tail_visible, "real bottom resumes latest buffered result")
    screenshot(logs, "rapid-wheel-resumed.png")


@pytest.mark.p1
def test_tail_in_padding_is_not_reported_as_visible(app_factory, isolated_git):
    app, _ = setup(app_factory, isolated_git)
    logs = open_logs(app)
    path = log_path(app, ready(logs, "Application started"))
    marker = "CLIPPED_TAIL_" + uuid.uuid4().hex
    path.write_text("".join(f"padding row {i}\n" for i in range(200)) + marker + "\n", encoding="utf-8")
    ready(logs, marker)
    logs.wait(tail_visible, "tail initially inside actual viewport")
    logs.click("logs-follow")
    logs.wait(lambda t: not log_state(t)["following"], "explicit pause at bottom")
    from file_lease import hold_open
    with hold_open(path) as entered:
        entered()
        # Move the clip upward by less than the content padding. Toolbar/header
        # height can change without changing the clipping contract under test.
        height = find(logs.tree(), "logs-root")["bounds"]["height"] / logs.scale() - 14
        tree = resize(logs, 1000, height)
        tail = find(tree, "logs-end")["bounds"]
        outer = find(tree, "logs-content")["bounds"]
        viewport = find(tree, "logs-viewport")["bounds"]
        bottom = tail["y"] + tail["height"]
        assert viewport["y"] + viewport["height"] < bottom <= outer["y"] + outer["height"], "fixture must place the tail inside padding but outside the clip"
        assert not end_visible(tree), "padding is not painted log content"
        assert not log_state(tree)["following"]
    screenshot(logs, "tail-clipped-by-padding.png")
