"""Real daily files and replacements, with later polling unable to hide bad results."""
from pathlib import Path
import sys
import uuid
import pytest
from driver import find, git, wait_for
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


def next_result(logs, before, timeout=5):

    def completed():
        tree = logs.tree()
        if tree:
            stamp = log_state(tree)["refresh"]
            if stamp.startswith("自动读取 ") and stamp != before:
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
    path.write_text("".join(f"OLD_{prefix}_{i}: {'中' * 50}\n" for i in range(3000)), encoding="utf-8")
    tree = ready(logs, f"OLD_{prefix}_2999")
    logs.wait(end_visible, "old truncated tail is followed")
    assert log_state(tree)["truncated"]
    assert log_state(tree)["display_rows"] >= 1000
    assert 0 < log_state(tree)["painted_rows"] < 100, "large logs must not lay out every retained row"
    if paused:
        tree = scroll_up_and_pause(logs, 30)
    original = find(tree, "logs-content")["text"]
    original_anchor = anchor(tree)
    tree = next_result(logs, log_state(tree)["refresh"])
    baseline = log_state(tree)["refresh"]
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
    old = path.read_bytes()
    if mode == "new-year":
        assert path.name == "operations-2030-12-31.log"
        yesterday = path
        today = path.with_name("operations-2031-01-01.log")
    else:
        yesterday = path.rename(path.with_suffix(".archived"))
        today = path
    assert not today.exists()
    tree = wait_for(lambda: current if (current := logs.tree()) and log_path(app, current) == today
                    and find(current, "logs-content")["text"] == "No logs recorded today." else None,
                    timeout=25, description="missing daily file automatically selected")
    assert not today.exists()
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
    baseline = log_state(next_result(logs, log_state(tree)["refresh"]))["refresh"]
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
