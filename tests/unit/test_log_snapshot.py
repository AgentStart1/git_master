"""Only a refresh boundary permits another log collection."""
import pytest
import accessibility


def collect(monkeypatch, stamps, trees):
    probes = iter(stamps)
    reads = iter(trees)
    monkeypatch.setattr(accessibility, "_log_stamp", lambda *_: next(probes))
    monkeypatch.setattr(accessibility, "_read_tree", lambda *_: next(reads))
    return accessibility._snapshot(1, "Git Master · 操作日志")


def test_stable_error_without_notice_is_not_retried(monkeypatch):
    stamp = "自动读取 00:00:01.000 · 第 2 次"
    tree = {"state": {"refresh": stamp}, "children": [{"id": "logs-refresh-error"}]}
    assert collect(monkeypatch, [(1, stamp)] * 2, [tree]) is tree
    assert tree["state"]["retries"] == 0


def test_same_stamp_on_different_window_is_rejected(monkeypatch):
    with pytest.raises(AssertionError, match="window changed"):
        collect(monkeypatch, [(1, "same"), (2, "same")], [{"state": {"refresh": "same"}}])


def test_no_switch_to_new_window_on_retry(monkeypatch):
    with pytest.raises(AssertionError, match="window changed"):
        collect(monkeypatch, [(1, "a"), (1, "b"), (2, "b")], [{"state": {"refresh": "a"}}])


def test_inflight_status_cannot_be_combined_with_completed_stamp(monkeypatch):
    done = "自动读取 00:00:01.000 · 第 2 次"
    trees = [{"state": {"refresh": stamp}} for stamp in ("正在自动读取", done)]
    assert collect(monkeypatch, [(1, done)] * 4, trees) is trees[1]
    assert trees[1]["state"]["retries"] == 1


def test_continuous_changes_fail_within_three_attempts(monkeypatch):
    with pytest.raises(AssertionError, match="three consecutive"):
        collect(monkeypatch, [(1, "a"), (1, "b")] * 3, [{"state": {"refresh": "a"}}] * 3)


@pytest.mark.parametrize("sample,reason", [
    (("自动读取", 7, True, None), "expected 手动刷新"),
    (("手动刷新", 7, False, None), "expected native read failure"),
    (("手动刷新", 7, True, True), "first refresh failed"),
    (("自动读取", 8, True, None), "missed refresh"),
    (("手动刷新", 7, False, False), "unexpected native buffer"),
])
def test_first_native_result_cannot_be_replaced(sample, reason):
    from log_probe import LogProbe

    probe = LogProbe.__new__(LogProbe)
    probe.record = lambda *args, **fields: None
    probe.pump = lambda: None
    probe.call = lambda stage, api, operation: operation()
    queued = sample[3] is not None
    samples = iter([sample, ("手动刷新", 7, not queued, True)])
    probe.sample = lambda viewport: next(samples)
    with pytest.raises(AssertionError, match=reason):
        probe.expect("手动刷新", number=7, newer_than=6, error=not queued,
                     pending=True if queued else None)
    assert next(samples)[1] == 7


def test_status_change_during_native_name_read_is_not_evidence(monkeypatch):
    from types import SimpleNamespace
    import log_probe

    probe = log_probe.LogProbe.__new__(log_probe.LogProbe)
    native = SimpleNamespace(CurrentName="Cannot read")
    probe.status = SimpleNamespace(element_info=SimpleNamespace(element=native),
                                   name="Cannot read", clear_cache=lambda: None)
    stamps = iter(["手动刷新 00:00:01.000 · 第 7 次", "自动读取 00:00:02.000 · 第 8 次"])
    monkeypatch.setattr(log_probe, "live_description", lambda _: next(stamps))
    assert probe.sample() is None


@pytest.mark.parametrize("payload", ["unicode", "rows"])
@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_compact_snapshot_restarts_after_interrupted_enumeration(monkeypatch, payload, platform):
    """Force one change after enumeration without racing the desktop's next timer."""
    from types import SimpleNamespace
    import log_probe

    if payload == "unicode":
        raw = ("中" * 100_000 + "END\n").encode()
        expected = raw[-256 * 1024:].decode(errors="ignore").rstrip("\n")
    else:
        expected = "\n".join(f"OLD_{i}" for i in range(1000, 3000))

    probe = log_probe.LogProbe.__new__(log_probe.LogProbe)
    probe.status, probe.viewport, probe.select = object(), object(), object()
    element = SimpleNamespace(GetCurrentPropertyValue=lambda key: expected)
    probe.content = SimpleNamespace(element_info=SimpleNamespace(element=element))
    seq = 2
    events = []
    probe.record = lambda event, **fields: events.append((event, fields))
    probe.children = lambda: {"logs-status"} | ({"logs-truncated"} if seq == 3 else set())
    probe.sample = lambda viewport: ("自动读取", seq, False, False)

    def description(node):
        if node is probe.content:
            return expected
        if node is probe.select:
            return "daily.log"
        assert node is probe.status
        return f"自动读取 00:00:00.000 · 第 {seq} 次"

    monkeypatch.setattr(log_probe, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(log_probe, "live_description", description)
    observations = []

    def interrupt():
        nonlocal seq
        seq += 1
        observations.append(probe.read())

    resumed = probe.read(interrupt=interrupt)
    first, = observations
    samples = [first, resumed, probe.read()]
    assert [s["retries"] for s in samples] == [0, 1, 0]
    assert all(s["stamp"] == ("自动读取", 3) and s["truncated"] for s in samples)
    assert all(s["text"] == expected and not s["error"] for s in samples)
    assert [kind for kind, _ in events] == ["compact", "discard", "compact", "compact"]
