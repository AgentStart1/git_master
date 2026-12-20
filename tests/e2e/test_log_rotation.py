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
    from log_probe import LogProbe
    probe = logs.probe or LogProbe(logs)
    return probe.fresh_auto(error=False)


def next_result(logs, before):
    probe = logs.probe
    probe.expect("自动读取", number=before + 1, newer_than=before, error=False)
    read = probe.read()
    assert read["stamp"] == ("自动读取", before + 1), "missed refresh during property reads"
    assert not read["error"], "first refresh failed"
    return read


def stable(logs, read):
    from test_logs import completed_view
    tree = completed_view(logs, read["stamp"][1])
    state = log_state(tree)
    assert not state["refresh_error"]
    assert state["path"] == read["path"]
    assert state["truncated"] == read["truncated"]
    assert state["pending"] == read["pending"]
    assert find(tree, "logs-content")["text"] == read["text"]
    return tree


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
    old = "".join(f"OLD_{prefix}_{i}: {'中' * 50}\n" for i in range(3000)).encode()
    before_tail = baseline_refresh(logs)
    path.write_bytes(old)
    read = next_result(logs, before_tail)
    assert read["truncated"] and read["text"].endswith("中" * 50)
    tree = stable(logs, read)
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
            read = next_result(logs, baseline)
            baseline = read["stamp"][1]
            if read["pending"] or Path(read["path"]).resolve() == destination:
                break
            assert read["text"] == original
        else:
            pytest.fail("midnight rotation was not observed")
    else:
        read = next_result(logs, baseline)
    assert read["text"] == (original if paused else replacement)
    assert read["pending"] == paused
    tree = stable(logs, read)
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
    baseline = baseline_refresh(logs)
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
        read = next_result(logs, baseline)
        baseline = read["stamp"][1]
        if Path(read["path"]).resolve() == today:
            break
        assert mode == "new-year" and Path(read["path"]).resolve() == yesterday
        assert "Application started" in read["text"]
    else:
        pytest.fail("missing daily file not selected")
    tree = stable(logs, read)
    assert log_path(app, tree) == today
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
    marker = "LONG_END_" + uuid.uuid4().hex
    data = "old\n" + character * count + marker + "\n"
    raw = data.encode("utf-8")
    baseline = baseline_refresh(logs)
    path.write_bytes(raw)
    # Independently compute the exact suffix on UTF-8 scalar boundaries.
    expected = data.encode("utf-8")[-256 * 1024:].decode("utf-8", errors="ignore").rstrip("\n")
    read = next_result(logs, baseline)
    assert read["text"] == expected and read["truncated"]
    tree = stable(logs, read)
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
def test_snapshot_across_refresh(app_factory, isolated_git, payload):
    """Suspend an enumerated list until an independent read sees the next revision."""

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
    baseline = baseline_refresh(logs)
    observations = []

    def interrupted():
        # The old list is held, but writing must still follow the actual baseline.
        assert logs.probe.sample()[:2] == ("自动读取", baseline)
        path.write_bytes(data)
        observations.append(next_result(logs, baseline))

    resumed = logs.probe.read(interrupt=interrupted)
    first, = observations
    samples = [first, resumed, logs.probe.read()]
    assert all(r["text"] == expected and not r["error"] for r in samples)
    assert all(r["stamp"] == ("自动读取", baseline + 1) for r in samples)
    assert [r["truncated"] for r in samples] == [True, True, True]
    assert resumed["retries"] == 1
    stable(logs, first)
