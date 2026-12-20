"""Real daily files and replacements, with later polling unable to hide bad results."""
from pathlib import Path
import sys
import uuid
import pytest
from accessibility import control
from driver import find, git
from test_logs import (setup, open_logs, ready, log_path, log_state, end_visible,
                       anchor, assert_same_anchor, scroll_up_and_pause)
from test_task_status import screenshot


def year_end():
    # The Linux CI desktop advances normally through midnight in an isolated
    # process clock. No machine clock changes or application test hooks.
    library, = Path("/usr/lib").glob("*/faketime/libfaketime.so.1")
    return {"LD_PRELOAD": str(library), "FAKETIME": "@2030-12-31 23:59:40",
            "FAKETIME_DONT_FAKE_MONOTONIC": "1", "NO_FAKE_STAT": "1", "TZ": "UTC"}


ROLLOVER = "new-year" if sys.platform == "linux" else "atomic-replace"


def baseline_refresh(logs):
    """Synchronize on an idle, completed auto read before changing the file."""
    stamp = log_state(logs.tree())["refresh"]
    def fresh(tree):
        state = log_state(tree)
        return (state["completed"] and state["refresh"].startswith("自动读取 ") and
                state["refresh"] != stamp and not state["refresh_error"])
    return log_state(logs.wait(fresh, "completed automatic baseline"))["refresh"]


def next_result(logs, before, timeout=5):
    from driver import wait_for

    def sequence(stamp):
        assert " · 第 " in stamp, "expected a completed refresh"
        return int(stamp.rsplit(" · 第 ", 1)[1].split()[0])

    previous = sequence(before)

    def completed():
        tree = logs.tree()
        if tree:
            stamp = log_state(tree)["refresh"]
            if log_state(tree)["completed"] and stamp.startswith("自动读取 ") and stamp != before:
                assert sequence(stamp) == previous + 1, "missed refresh"
                assert not log_state(tree)["refresh_error"], "first refresh failed"
                return tree

    return wait_for(completed, timeout=timeout, description="first new automatic refresh")


@pytest.mark.p1
@pytest.mark.parametrize("mode", ["rename", "copy-truncate", ROLLOVER])
@pytest.mark.parametrize("paused", [False, True], ids=["following", "paused"])
def test_rotation_replaces_the_tail_and_preserves_follow_mode(
        app_factory, isolated_git, mode, paused):
    app, _ = setup(app_factory, isolated_git, process_env=year_end() if mode == "new-year" else None)
    logs = open_logs(app)
    tree = ready(logs, "Application started")
    path = log_path(app, tree)
    if mode == "new-year":
        assert path.name == "operations-2030-12-31.log"
    prefix = uuid.uuid4().hex
    # Both limits apply to the initial snapshot; replacement is deliberately short.
    before_tail = baseline_refresh(logs)
    path.write_text("".join(f"OLD_{prefix}_{i}: {'中' * 50}\n" for i in range(3000)), encoding="utf-8")
    tree = next_result(logs, before_tail)
    assert f"OLD_{prefix}_2999" in find(tree, "logs-content")["text"]
    assert log_state(tree)["completed"]
    logs.wait(end_visible, "old truncated tail is followed")
    assert log_state(tree)["truncated"]
    assert log_state(tree)["display_rows"] >= 1000
    assert 0 < log_state(tree)["painted_rows"] < 100, "large logs must not lay out every retained row"
    if paused:
        tree = scroll_up_and_pause(logs, 30)
    original = find(tree, "logs-content")["text"]
    original_anchor = anchor(tree)
    baseline = baseline_refresh(logs)
    replacement = f"NEW_{prefix}\nFINAL_{prefix}"
    destination = path
    if mode == "rename":
        path.rename(path.with_suffix(f".{prefix}.rotated"))
    elif mode == "new-year":
        destination = path.with_name("operations-2031-01-01.log")
    if mode == "atomic-replace":
        incoming = path.with_suffix(".incoming")
        incoming.write_text(replacement + "\n", encoding="utf-8")
        incoming.replace(path)
    else:
        destination.write_text(replacement + "\n", encoding="utf-8")
    if mode == "new-year":
        # Keep checking each result so a later poll cannot mask the first change.
        import time
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            tree = next_result(logs, baseline)
            baseline = log_state(tree)["refresh"]
            if log_state(tree)["pending"] or log_path(app, tree) == destination:
                break
            assert find(tree, "logs-content")["text"] == original
        else:
            pytest.fail("midnight rotation was not observed")
    else:
        tree = next_result(logs, baseline)
    if paused:
        assert not log_state(tree)["following"]
        assert log_state(tree)["pending"]
        assert log_path(app, tree) == path
        assert find(tree, "logs-content")["text"] == original
        assert_same_anchor(tree, original_anchor)
        logs.click("logs-follow")
        tree = logs.wait(lambda t: log_state(t)["following"], "resume buffered replacement")
    assert find(tree, "logs-content")["text"] == replacement
    assert log_path(app, tree) == destination
    assert not log_state(tree)["truncated"]
    assert not log_state(tree)["pending"]
    logs.wait(end_visible, "short replacement followed after dropping truncation notice")
    screenshot(logs, "rotated-tail.png")


@pytest.mark.p1
@pytest.mark.parametrize("mode", ["new-year" if sys.platform == "linux" else "archive"])
def test_missing_daily_file_then_automatic_writer_recovers(app_factory, isolated_git, mode):
    app, repo = setup(app_factory, isolated_git, process_env=year_end() if mode == "new-year" else None)
    logs = open_logs(app)
    tree = ready(logs, "Application started")
    path = log_path(app, tree)
    baseline = baseline_refresh(logs)
    old = path.read_bytes()
    if mode == "new-year":
        assert path.name == "operations-2030-12-31.log"
        yesterday = path
        today = path.with_name("operations-2031-01-01.log")
    else:
        yesterday = path.rename(path.with_suffix(".archived"))
        today = path
    assert not today.exists()
    import time
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        tree = next_result(logs, baseline)
        baseline = log_state(tree)["refresh"]
        if log_path(app, tree) == today:
            break
        assert mode == "new-year" and log_path(app, tree) == yesterday
        assert "Application started" in find(tree, "logs-content")["text"]
    else:
        pytest.fail("missing daily file not selected")
    assert find(tree, "logs-content")["text"] == "No logs recorded today."
    assert not today.exists()
    copy = control(logs, "logs-copy")
    assert not copy.enabled and not copy.can_activate
    assert not find(tree, "logs-copy")["interactive"]
    assert log_state(tree)["following"]
    (repo / "tracked.txt").write_text("stage after rotation\n", encoding="utf-8")
    app.tab("change")
    app.click("worktree-refresh")
    app.change(repo, "tracked.txt", "stage")
    assert git(repo, "show", ":tracked.txt").strip() == "stage after rotation"
    logs.window_geometry()  # Return to the native log window before observing its paint.
    tree = ready(logs, "worktree operation=stage END success=true")
    assert log_path(app, tree) == today
    assert "Application started" not in find(tree, "logs-content")["text"]
    assert yesterday.read_bytes() == old
    assert "worktree operation=stage END success=true" in today.read_text(encoding="utf-8")
    logs.wait(end_visible, "daily writer entry automatically followed")


@pytest.mark.p1
@pytest.mark.parametrize("character,count", [("中", 100_000), ("x", 300_000)], ids=["unicode", "ascii"])
def test_oversized_final_entry_remains_readable_and_followed(
        app_factory, isolated_git, character, count):
    app, _ = setup(app_factory, isolated_git)
    logs = open_logs(app)
    tree = ready(logs, "Application started")
    path = log_path(app, tree)
    baseline = baseline_refresh(logs)
    marker = "LONG_END_" + uuid.uuid4().hex
    data = "old\n" + character * count + marker + "\n"
    path.write_bytes(data.encode("utf-8"))
    # Independently compute the exact suffix on UTF-8 scalar boundaries.
    expected = data.encode("utf-8")[-256 * 1024:].decode("utf-8", errors="ignore").rstrip("\n")
    tree = next_result(logs, baseline)
    assert find(tree, "logs-content")["text"] == expected
    assert log_state(tree)["truncated"]
    assert log_state(tree)["following"]
    assert find(tree, "logs-copy")["interactive"]
    root = find(tree, "logs-root")["bounds"]
    for identifier in ("logs-follow", "logs-refresh", "logs-copy", "logs-close", "logs-content"):
        bounds = find(tree, identifier)["bounds"]
        assert root["y"] <= bounds["y"] < bounds["y"] + bounds["height"] <= root["y"] + root["height"], identifier
    logs.wait(end_visible, "oversized final entry followed")
    screenshot(logs, "oversized-final-entry.png")


@pytest.mark.p1
def test_late_observer_cannot_accept_recovery_as_first_read(app_factory, isolated_git):
    app, _ = setup(app_factory, isolated_git)
    logs = open_logs(app)
    tree = ready(logs, "Application started")
    path = log_path(app, tree)
    baseline = baseline_refresh(logs)
    path.rename(path.with_suffix(".before-error"))
    path.mkdir()
    try:
        with pytest.raises(AssertionError, match="first refresh failed"):
            next_result(logs, baseline)
        logs.wait(lambda t: log_state(t)["refresh_error"], "first refresh failed")
    finally:
        path.rmdir()
    path.write_text("recovered", encoding="utf-8")
    ready(logs, "recovered")
    with pytest.raises(AssertionError, match="missed refresh"):
        next_result(logs, baseline)


@pytest.mark.p1
@pytest.mark.parametrize("payload", ["unicode", "rows"])
def test_snapshot_across_refresh(app_factory, isolated_git, monkeypatch, payload):
    """Suspend an enumerated list until an independent read sees the next revision."""
    import accessibility

    app, _ = setup(app_factory, isolated_git)
    logs = open_logs(app)
    initial = ready(logs, "Application started")
    assert not log_state(initial)["truncated"]
    path = log_path(app, initial)
    if payload == "unicode":
        data = ("中" * 100_000 + "END\n").encode()
        expected = data[-256 * 1024:].decode(errors="ignore").rstrip("\n")
    else:
        lines = [f"OLD_{i}" for i in range(3000)]
        data = ("\n".join(lines) + "\n").encode()
        expected = "\n".join(lines[-2000:])
    original = accessibility.controls
    observations = []
    baseline = baseline_refresh(logs)

    def interrupted(pid, title, **kwargs):
        for item in original(pid, title, **kwargs):
            if not kwargs and not observations:
                key = (item.native.element_info.automation_id if sys.platform == "win32"
                       else item.native.get_accessible_id())
                if key == "logs-status":
                    observations.append(None)  # Nested observations run uninterrupted.
                    path.write_bytes(data)
                    observations[0] = next_result(logs, baseline)
            yield item

    monkeypatch.setattr(accessibility, "controls", interrupted)
    resumed = logs.tree()
    first, = observations
    trees = [first, resumed, logs.tree()]
    assert all(find(t, "logs-content")["text"] == expected for t in trees)
    stamps = [log_state(t)["refresh"] for t in trees]
    assert stamps == [stamps[0]] * 3
    flags = [log_state(t)["truncated"] for t in trees]
    assert flags == [True, True, True], (stamps, flags)
    assert resumed["state"]["retries"] == 1
    assert all(log_state(t)["completed"] and not log_state(t)["refresh_error"] for t in trees)
