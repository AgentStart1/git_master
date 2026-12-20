"""Open real application logs through desktop controls and verify bounded feedback."""
from pathlib import Path
import hashlib
import uuid
import sys
import time
import pytest
from log_probe import LogProbe, revision
from log_view import TITLE, InterruptedView, bounds, log_root, stable_view
from contextlib import ExitStack
from driver import App, find, make_repo, git, wait_for, assert_copied_text
from test_task_status import screenshot


class LogWindow(App):
    """A second native window in the same process, with one subscription lifetime."""

    def __init__(self, app):
        self.proc, self.artifacts = app.proc, app.artifacts
        self.window, self.window_title = None, TITLE
        root = wait_for(lambda: log_root(self.proc.pid), description="painted log window")
        self.expected_window = root.window
        self.window_geometry()
        if sys.platform == "win32":
            assert self.window == root.window[0]
        assert not getattr(app, "log_listeners", None), "previous window still bound"
        self.listeners = app.log_listeners = app.listeners.enter_context(ExitStack())
        app.log_probe = LogProbe(self)

    def control_bounds(self, key):
        self.probe.check_window()
        return self.probe.call("control", key, lambda: bounds(self.probe.nodes[key]))

    def observe(self, **options):
        started = time.perf_counter()
        self.probe.pump()
        view = stable_view(self.probe, **options)
        if view is None:
            return None
        body = view.data.body.encode()
        record = dict(completed=view.completed, truncated=view.data.truncated, pending=view.pending,
                      following=view.following, display_rows=view.display_rows, painted_rows=view.painted_rows,
                      refresh=view.refresh if view.completed else "incomplete", error=bool(view.refresh_error),
                      stamps=self.probe.last_trace, size=len(body), sha256=hashlib.sha256(body).hexdigest())
        if view.viewport:
            record.update(root=view.window.root, scale=view.scale, clip_y=view.viewport["y"], clip_height=view.viewport["height"])
            if view.end:
                rect = view.end["bounds"]
                record.update(end_y=rect["y"], end_height=rect["height"])
        if view.anchor:
            index, row, y = anchor(view)
            record.update(index=index, y=y, row_hash=hashlib.sha256(row.encode()).hexdigest())
        if view.top:
            rect = view.top["bounds"]
            offset = view.viewport["y"] - rect["y"]
            record.update(top_index=row_index(view.top), top_y=rect["y"], height=rect["height"],
                          fraction=max(0, offset) / rect["height"], settling=options.get("settling", False))
        self.probe.record("view", duration_ms=round((time.perf_counter() - started) * 1000, 2), **record)
        return view

    def wait(self, predicate, description="log display", **options):
        def observe():
            view = self.observe(**options)
            if view and predicate(view):
                return view
        return wait_for(observe, description=description, transient=InterruptedView)

    def paint(self, predicate=bool, description="painted log display", **options):
        return self.wait(predicate, description, paint=True, **options)


def row_index(row):
    return int(row["id"].removeprefix("logs-row-"))


def open_logs(app):
    app.click("open-logs-btn")
    return LogWindow(app)


def closed(app):
    wait_for(lambda: log_root(app.proc.pid) is None, description="log window closed")
    probe = app.log_probe
    app.log_listeners.close()
    assert probe.closed
    if sys.platform != "win32":
        assert not probe.wake.active and not probe.wake.inbox and probe.calls.closed
    app.log_listeners = app.log_probe = None


def ready(app, contains):
    return app.wait(lambda view: view.data.path and contains in view.data.body,
                    "displayed application logs", marker=contains)


def log_path(app, tree):
    path = Path(tree.data.path).resolve()
    assert path.is_relative_to((app.artifacts / "state").resolve()), "only isolated test logs may be changed"
    return path


def setup(app_factory, isolated_git, **options):
    root = isolated_git / "workspace"
    repo = make_repo(root / "project")
    app = app_factory(root, **options)
    app.select(0, repo)
    return app, repo


def manual_result(logs, baseline, path, *, error=False, truncated=False):
    logs.click("logs-refresh")
    read = logs.probe.expect("手动刷新", newer_than=baseline, number=baseline + 1,
                             error=error, pending=False, full=True)
    assert Path(read["path"]).resolve() == path
    assert read["truncated"] == truncated
    return read["text"]


@pytest.mark.p1
def test_application_logs_entry_refresh_copy_and_return(app_factory, isolated_git):
    app, repo = setup(app_factory, isolated_git)
    (repo / "tracked.txt").write_text("logged stage action\n", encoding="utf-8")
    app.tab("change")
    app.click("worktree-refresh")
    app.change(repo, "tracked.txt", "stage")
    logs = open_logs(app)
    tree = ready(logs, "worktree operation=stage END success=true")
    assert "Application started" in tree.data.body
    assert find(app.tree(), "worktree-content"), "main window stays on Git Change"
    app.click("open-logs-btn")
    logs.window_geometry()  # Exactly one independently titled log window must exist.
    path = log_path(app, tree)
    baseline = logs.probe.fresh_auto(error=False)
    marker = "LOG_REFRESH_AND_COPY_" + uuid.uuid4().hex
    with path.open("a", encoding="utf-8") as log:
        log.write(marker + "\n")
    clicked = manual_result(logs, baseline, path)
    assert marker in clicked
    tree = ready(logs, marker)
    assert tree.data.body == clicked
    assert_copied_text(logs, "logs-copy", tree.data.body)
    screenshot(logs, "application-logs.png")
    logs.click("logs-close")
    closed(app)
    tree = app.wait(lambda t: find(t, "worktree-content"), "main Git Change remains available")
    assert tree["state"]["tab"] == "change"
    assert Path(tree["state"]["path"]).resolve() == repo.resolve()
    assert git(repo, "show", ":tracked.txt") == "logged stage action\n"


@pytest.mark.p1
def test_large_logs_are_bounded_and_really_scroll(app_factory, isolated_git):
    app, _ = setup(app_factory, isolated_git)
    logs = open_logs(app)
    tree = ready(logs, "Application started")
    path = log_path(app, tree)
    baseline = logs.probe.fresh_auto(error=False)
    marker = "FINAL_LOG_ENTRY_" + uuid.uuid4().hex
    path.write_text("".join(f"ENTRY {i}: synthetic log content for scrolling\n" for i in range(12000)) + marker + "\n", encoding="utf-8")
    clicked = manual_result(logs, baseline, path, truncated=True)
    assert marker in clicked
    tree = ready(logs, marker)
    assert tree.data.body == clicked
    content = tree.data.body
    assert len(content.encode("utf-8")) <= 256 * 1024
    assert len(content.splitlines()) <= 2000
    assert "ENTRY 0:" not in content
    assert tree.data.truncated
    tree = logs.paint(end_visible, "newest log initially followed")
    tree = scroll_up_and_pause(logs, 100)
    before = anchor(tree)[0]
    for _ in range(25):
        if end_visible(tree):
            break
        previous_index = anchor(tree)[0]
        # Keep each native wheel event within Windows' signed 16-bit delta.
        logs.scroll("logs-content", -100)
        tree = logs.paint(lambda t: end_visible(t) or anchor(t)[0] > previous_index,
            "log viewport moved after wheel input")
    assert end_visible(tree), "final log entry must be painted inside viewport"
    assert anchor(tree)[0] > before
    assert tree.end["text"] == marker
    screenshot(logs, "application-logs-scrolled.png")


def anchor(tree):
    node = tree.anchor
    assert node and node.get("bounds"), "a real fully visible log row must be painted"
    return row_index(node), node["text"], node["bounds"]["y"]


def assert_same_anchor(tree, previous):
    current = anchor(tree)
    assert current[:2] == previous[:2], "the same displayed row must remain visible"
    assert abs(current[2] - previous[2]) < 1, "the paused painted row must not move"


def scroll_up_and_pause(logs, steps, *, position=anchor):
    logs.scroll("logs-content", steps)
    return settled_paused_scroll(logs, position=position)


def settled_paused_scroll(logs, *, position=anchor):
    candidate = None
    since = None

    def settled(tree):
        nonlocal candidate, since
        if (tree.following or end_visible(tree)
                or not (tree.anchor if position is anchor else tree.top)):
            candidate = since = None
            return False
        current = (logs.probe.interruptions, tree.window, tree.viewport, tree.data.path, tree.pending,
                   tree.refresh_error, tree.data.truncated, tree.data.body,
                   position(tree))
        ticks = time.monotonic()
        if candidate != current:
            candidate, since = current, ticks
            return False
        return ticks - since >= 2

    return logs.paint(settled, "native wheel batch settled before log update", settling=True)


def tail_inside(viewport, row, scale, minimum=0):
    # Native rectangles are screen pixels. Compare in GPUI logical units.
    bottom = (row["y"] + row["height"] - viewport["y"]) / scale
    return row["height"] > 0 and 0 < bottom and minimum <= bottom <= viewport["height"] / scale + 0.5


def tail_visible(tree, minimum=0):
    if not tree.viewport or not tree.end or not tree.end.get("bounds"):
        return False
    return tail_inside(tree.viewport, tree.end["bounds"], tree.scale, minimum)


def end_visible(tree):
    return tail_visible(tree, minimum=19.2)


@pytest.mark.p1
def test_missing_logs_and_read_error_can_refresh_and_recover(app_factory, isolated_git):
    app, _ = setup(app_factory, isolated_git)
    logs = open_logs(app)
    tree = ready(logs, "Application started")
    path = log_path(app, tree)
    baseline = logs.probe.fresh_auto(error=False)
    path.unlink()
    empty = "No logs recorded today."
    assert manual_result(logs, baseline, path) == empty
    tree = ready(logs, empty)
    assert not tree.data.copy_enabled
    baseline = logs.probe.fresh_auto(error=False)
    path.mkdir()
    try:
        assert manual_result(logs, baseline, path, error=True) == empty
        tree = logs.wait(lambda t: t.refresh_error is not None, "read error shown")
        assert "Cannot read" in tree.data.status
        assert tree.data.body == "No logs recorded today."
        assert logs.control_bounds("logs-close")
        assert not tree.data.copy_enabled
        screenshot(logs, "application-logs-read-error.png")
        baseline = logs.probe.fresh_auto(error=True)
    finally:
        path.rmdir()
    path.write_text("RECOVERED_LOG_MARKER\n", encoding="utf-8")
    assert manual_result(logs, baseline, path) == "RECOVERED_LOG_MARKER"
    tree = ready(logs, "RECOVERED_LOG_MARKER")
    assert tree.refresh_error is None and tree.data.copy_enabled


@pytest.mark.p1
def test_closing_loading_logs_does_not_reopen_on_completion(app_factory, isolated_git):
    from file_lease import hold_open, operation_file
    app, repo = setup(app_factory, isolated_git)
    with hold_open(operation_file(app)) as entered:
        logs = open_logs(app)
        entered()
        logs.wait(lambda t: not t.data.path and not t.completed, "log read pending")
        logs.click("logs-close")
        closed(app)
    logs = open_logs(app)
    ready(logs, "Application started")
    if sys.platform == "win32":
        import pyautogui
        logs.window_geometry()
        pyautogui.hotkey("alt", "f4")
    else:
        logs.click("logs-close")
    closed(app)
    logs = open_logs(app)
    ready(logs, "Application started")
    logs.click("logs-close")
    closed(app)
    assert Path(app.tree()["state"]["path"]).resolve() == repo.resolve()


def append_lines(path, lines):
    with path.open("a", encoding="utf-8") as log:
        log.write(lines)


@pytest.mark.p1
def test_logs_auto_refresh_follow_pause_and_resume(app_factory, isolated_git):
    app, _ = setup(app_factory, isolated_git)
    logs = open_logs(app)
    tree = ready(logs, "Application started")
    path = log_path(app, tree)
    marker = "AUTO_FOLLOW_" + uuid.uuid4().hex
    append_lines(path, "".join(f"reading entry {i}\n" for i in range(200)) + marker + "\n")
    tree = ready(logs, marker)  # No Refresh click.
    tree = logs.paint(end_visible, "automatic append followed into view")
    assert tree.following
    tree = scroll_up_and_pause(logs, 20)
    original = tree.data.body
    original_anchor = anchor(tree)
    assert not tree.pending
    next_marker = "PAUSED_APPEND_" + uuid.uuid4().hex
    append_lines(path, next_marker + "\n")
    tree = logs.paint(lambda t: t.pending, "new logs read while follow paused")
    assert tree.data.body == original
    assert_same_anchor(tree, original_anchor)
    screenshot(logs, "logs-follow-paused.png")
    logs.click("logs-follow")
    tree = ready(logs, next_marker)
    tree = logs.paint(lambda t: t.following and end_visible(t), "follow latest button resumes and scrolls")
    assert not tree.pending
    logs.scroll("logs-content", 20)
    logs.wait(lambda t: not t.following, "pause before natural scroll resume")
    append_lines(path, "SCROLL_RESUME_" + next_marker + "\n")
    logs.wait(lambda t: t.pending, "second append buffered")
    logs.scroll("logs-content", -100)
    tree = ready(logs, "SCROLL_RESUME_" + next_marker)
    tree = logs.paint(lambda t: t.following and end_visible(t), "scroll to bottom resumes latest")
    screenshot(logs, "logs-follow-latest.png")


@pytest.mark.p1
def test_paused_logs_keep_position_when_bounded_tail_rolls(app_factory, isolated_git):
    app, _ = setup(app_factory, isolated_git)
    logs = open_logs(app)
    tree = ready(logs, "Application started")
    path = log_path(app, tree)
    prefix = uuid.uuid4().hex
    append_lines(path, "".join(f"ORIGINAL_{prefix}_{i}\n" for i in range(2100)))
    tree = ready(logs, f"ORIGINAL_{prefix}_2099")
    logs.paint(end_visible, "bounded initial tail followed")
    tree = scroll_up_and_pause(logs, 30)
    original = tree.data.body
    original_anchor = anchor(tree)
    assert not tree.pending
    append_lines(path, "".join(f"ROLLED_{prefix}_{i}\n" for i in range(2200)))
    tree = logs.paint(lambda t: t.pending, "rolled tail buffered")
    assert tree.data.body == original
    assert_same_anchor(tree, original_anchor)
    logs.click("logs-follow")
    tree = ready(logs, f"ROLLED_{prefix}_2199")
    tree = logs.paint(end_visible, "latest rolled tail followed")
    assert "ORIGINAL_" + prefix not in tree.data.body
    assert len(tree.data.body.splitlines()) <= 2000


@pytest.mark.p1
def test_auto_refresh_failure_retains_content_and_recovers(app_factory, isolated_git):
    app, _ = setup(app_factory, isolated_git)
    logs = open_logs(app)
    tree = ready(logs, "Application started")
    path = log_path(app, tree)
    original = tree.data.body
    path.unlink()
    path.mkdir()
    try:
        tree = logs.paint(lambda t: t.refresh_error is not None, "automatic read error surfaced",
                          keys=("logs-status",))
        assert tree.data.body == original
        assert "Cannot read" in tree.data.status
        assert 0 < tree.window.controls["logs-status"]["height"] <= 24 * tree.scale
    finally:
        path.rmdir()
    marker = "AUTO_RECOVERED_" + uuid.uuid4().hex
    path.write_text(marker + "\n", encoding="utf-8")
    tree = ready(logs, marker)
    assert tree.refresh_error is None
    assert tree.following


@pytest.mark.p1
@pytest.mark.parametrize("mode", ["automatic", "manual", "late-status", "late-tree"])
def test_paused_read_errors_preserve_content_and_viewport(app_factory, isolated_git, mode):
    app, _ = setup(app_factory, isolated_git)
    logs = open_logs(app)
    tree = ready(logs, "Application started")
    path = log_path(app, tree)
    marker = "PAUSED_ERROR_" + uuid.uuid4().hex
    append_lines(path, "".join(f"paused error entry {i}\n" for i in range(200)) + marker + "\n")
    ready(logs, marker)
    logs.paint(end_visible, "ready to pause before read error")
    tree = scroll_up_and_pause(logs, 20)
    original = tree.data.body
    original_anchor = anchor(tree)
    backup = path.with_suffix(".saved")
    probe = logs.probe
    try:
        path.rename(backup)
        path.mkdir()
        tree = logs.paint(lambda t: t.refresh_error and
                         t.refresh.startswith("自动读取 "), "automatic read failed", keys=("logs-status",))
        if mode != "automatic":
            baseline = probe.fresh_auto(error=True)
            logs.click("logs-refresh")
            if mode == "late-status":
                # Deliberately miss the manual result, without another click.
                probe.expect("自动读取", number=baseline + 2, newer_than=baseline + 1, error=True)
                missed = f"missed refresh: expected {baseline + 1}, observed 自动读取 {baseline + 2}$"
                with pytest.raises(AssertionError, match=missed):
                    probe.expect("手动刷新", number=baseline + 1, newer_than=baseline, error=True)
            else:
                probe.expect("手动刷新", number=baseline + 1, newer_than=baseline, error=True)
                if mode == "late-tree":
                    probe.expect("自动读取", number=baseline + 2, newer_than=baseline + 1, error=True)
            tree = completed_view(logs, baseline + (1 if mode == "manual" else 2), keys=("logs-status",))
            assert tree.refresh_error
            assert log_path(app, tree) == path
        screenshot(logs, f"paused-{mode}-read-error.png")
        assert tree.data.body == original, "read errors must retain the paused snapshot"
        assert_same_anchor(tree, original_anchor)
        assert not tree.following
        assert tree.window.controls["logs-status"]["height"] <= 24 * tree.scale
    finally:
        if path.is_dir():
            path.rmdir()
        if backup.exists():
            backup.rename(path)
    resumed = "RECOVER_PAUSED_" + uuid.uuid4().hex
    append_lines(path, resumed + "\n")
    tree = logs.paint(lambda t: t.completed and t.refresh_error is None
                     and t.pending, "failed paused read recovers into buffer")
    assert not tree.following
    assert log_path(app, tree) == path
    assert tree.data.body == original
    assert_same_anchor(tree, original_anchor)
    logs.click("logs-follow")
    tree = ready(logs, resumed)
    assert tree.data.body == original + "\n" + resumed
    assert log_path(app, tree) == path
    assert tree.following and not tree.pending
    assert not tree.refresh_error
    logs.paint(end_visible, "recovered pending logs followed")


def completed_view(logs, minimum, *, paint=True, keys=()):
    observe = logs.paint if paint else logs.wait
    tree = observe(lambda t: t.completed, "stable completed log view", keys=keys)
    assert revision(tree.refresh)[1] >= minimum, "stale full log view"
    return tree


def redirected_logs(app_factory, isolated_git):
    # Separate directory entries let an old open remain blocked on its own file
    # while a new window or queued request opens the replacement independently.
    root = isolated_git / "workspace"
    make_repo(root / "project")
    link = isolated_git / "active-logs"

    def attach(directory):
        directory.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            import _winapi
            _winapi.CreateJunction(str(directory), str(link))
        else:
            link.symlink_to(directory, target_is_directory=True)

    app = app_factory(root, state_link=(link, attach))
    logs = open_logs(app)
    tree = ready(logs, "Application started")
    old = log_path(app, tree)
    replacement = old.parents[2].parent / "new" / "GitMaster" / "logs" / old.name
    replacement.parent.mkdir(parents=True)

    def switch(destination=replacement):
        link.rename(isolated_git / ("previous-logs-" + uuid.uuid4().hex))
        attach(destination.parents[2])

    return app, logs, old, replacement, switch


@pytest.mark.p1
def test_closing_during_blocked_open_keeps_reopened_window_stable(app_factory, isolated_git):
    from file_lease import hold_open
    app, old_logs, path, replacement, switch = redirected_logs(app_factory, isolated_git)
    old_marker = "CLOSED_WINDOW_" + uuid.uuid4().hex
    path.write_text(old_marker + "\n", encoding="utf-8")
    ready(old_logs, old_marker)
    old_window = old_logs.window
    with hold_open(path) as entered:
        entered()
        old_logs.click("logs-close")
        closed(app)
        new_marker = "REOPENED_WINDOW_" + uuid.uuid4().hex
        replacement.write_text(new_marker + "\n", encoding="utf-8")
        switch()
        logs = open_logs(app)
        ready(logs, new_marker)
        logs.window_geometry()
        assert logs.window != old_window
        logs.click("logs-follow")
        tree = logs.paint(lambda t: not t.following, "new window explicitly paused")
        position = anchor(tree)
        baseline = tree.refresh
    reads = set()

    def unchanged(t):
        assert not t.following
        content = t.data.body
        assert new_marker in content and old_marker not in content
        assert_same_anchor(t, position)
        stamp = t.refresh
        if stamp.startswith("自动读取 ") and stamp != baseline:
            reads.add(stamp)
        return len(reads) >= 2

    logs.paint(unchanged, "new window remains unchanged through two subsequent reads")
    current_window = logs.window
    logs.window_geometry()
    assert logs.window == current_window
    screenshot(logs, "reopened-window-after-release.png")


@pytest.mark.p1
def test_queued_manual_refresh_is_serial_and_inflight_result_obeys_pause(app_factory, isolated_git):
    from file_lease import hold_open
    app, logs, path, replacement, switch = redirected_logs(app_factory, isolated_git)
    probe = logs.probe
    baseline = probe.fresh_auto(error=False)
    first = "CAPTURED_" + uuid.uuid4().hex
    second = "QUEUED_" + uuid.uuid4().hex
    path.write_text("".join(f"inflight entry {i}\n" for i in range(200)) + first + "\n", encoding="utf-8")
    replacement.write_text("".join(f"queued entry {i}\n" for i in range(200)) + second + "\n", encoding="utf-8")
    expected_first = path.read_text(encoding="utf8").rstrip("\n")
    expected_second = replacement.read_text(encoding="utf8").rstrip("\n")
    with ExitStack() as stack:
        with hold_open(path) as entered:
            entered()
            logs.wait(lambda t: t.refresh == "正在自动读取", "automatic read held")
            switch()
            next_open = stack.enter_context(hold_open(replacement))
            for _ in range(3):
                logs.click("logs-refresh")
            logs.wait(lambda t: t.refresh == "手动刷新已排队", "manual refresh queued")
            assert not next_open.requested(2.2), "overlapping read while first file is held"
        next_open()
        tree = ready(logs, first)
        assert tree.refresh == "正在手动刷新"
        logs.paint(end_visible, "first result followed before pausing inflight refresh")
        # The next path is distinct so a third open cannot hide behind
        # the already-broken lease on the queued manual read.
        third = replacement.parents[3] / "third" / "GitMaster" / "logs" / path.name
        third.parent.mkdir(parents=True)
        third.write_text("unexpected third read", encoding="utf-8")
        with hold_open(third) as overlap:
            switch(third)
            tree = scroll_up_and_pause(logs, 20)
            original_anchor = anchor(tree)
            # The lease spans the entire wheel and settling interval.
            assert not overlap.requested(0), "third read overlapped queued manual refresh"
            assert tree.refresh == "正在手动刷新"
            switch()
        probe.record("release")
    # The blocked automatic read consumed B+1 before the single queued read.
    probe.expect("手动刷新", number=baseline + 2, newer_than=baseline, error=False, pending=True)
    tree = completed_view(logs, baseline + 2)
    assert tree.pending and not tree.following
    assert not tree.refresh_error
    assert tree.data.body == expected_first
    assert tree.data.body.endswith(first)
    assert second not in tree.data.body
    assert_same_anchor(tree, original_anchor)
    logs.click("logs-follow")
    tree = ready(logs, second)
    assert tree.following and not tree.pending and not tree.refresh_error
    assert tree.data.body == expected_second
    logs.paint(end_visible, "queued result followed after explicit resume")
