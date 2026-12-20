"""Exact results may never be repaired by a later poll."""
from types import SimpleNamespace
import pytest
import log_probe
import log_view


def observer(monkeypatch, windows=False):
    probe = log_probe.LogProbe.__new__(log_probe.LogProbe)
    probe.logs = SimpleNamespace(expected_window=1)
    probe.nodes = {"logs-status": SimpleNamespace(window=1)}
    probe.window = 1
    probe.closed = False
    probe.record = lambda *args, **fields: None
    probe.pump = lambda: None
    probe.call = lambda stage, api, operation: operation()
    probe.status, probe.viewport, probe.select = object(), object(), object()
    monkeypatch.setattr(log_view, "WINDOWS", windows)
    monkeypatch.setattr(log_probe, "name", lambda _: "ok")
    return probe


@pytest.mark.parametrize("wrong,reason", [
    (dict(kind="自动读取"), "expected 手动刷新"),
    (dict(error=True), "first refresh failed"),
    (dict(pending=False), "unexpected native buffer"),
    (dict(number=8), "missed refresh"),
])
def test_first_native_result_cannot_be_replaced(monkeypatch, wrong, reason):
    probe = observer(monkeypatch)
    sample = dict(kind="手动刷新", number=7, error=False, pending=True)
    sample.update(wrong)
    def description(node):
        if node is probe.viewport:
            return "有待显示的更新" if sample["pending"] else "已暂停"
        return f"{sample['kind']} 00:00:01.000 · 第 {sample['number']} 次"
    monkeypatch.setattr(log_probe, "live_description", description)
    monkeypatch.setattr(log_probe, "name", lambda _: "Cannot read" if sample["error"] else "ok")
    with pytest.raises(AssertionError, match=reason):
        probe.expect("手动刷新", number=7, newer_than=6, error=False, pending=True)


@pytest.mark.parametrize("change", ["window", "closed", "inflight", "number", "missing-error"])
def test_bound_status_cannot_be_repaired_by_next_sample(monkeypatch, change):
    probe = observer(monkeypatch)
    done = "手动刷新 00:00:01.000 · 第 7 次"
    after = dict(inflight="正在自动读取", number="自动读取 00:00:02.000 · 第 8 次").get(change, done)
    stamps = iter([done, after, done])
    monkeypatch.setattr(log_probe, "live_description", lambda _: next(stamps))
    def name(_):
        if change == "window":
            probe.logs.expected_window = 2
        if change == "closed":
            probe.closed = True
        return "ok" if change == "missing-error" else "Cannot read"
    monkeypatch.setattr(log_probe, "name", name)
    reason = ("window changed" if change in ("window", "closed") else
              "expected native read failure" if change == "missing-error" else "missed refresh")
    with pytest.raises(AssertionError, match=reason):
        probe.expect("手动刷新", number=7, newer_than=6, error=True)
    assert next(stamps) == done


@pytest.mark.parametrize("payload", ["unicode", "rows"])
@pytest.mark.parametrize("windows", [False, True])
def test_interrupted_enumeration_cannot_mix_old_notice_with_new_text(monkeypatch, payload, windows):
    if payload == "unicode":
        raw = ("中" * 100_000 + "END\n").encode()
        expected = raw[-256 * 1024:].decode(errors="ignore").rstrip("\n")
    else:
        expected = "\n".join(f"OLD_{i}" for i in range(1000, 3000))
    probe = observer(monkeypatch, windows)
    element = SimpleNamespace(GetCurrentPropertyValue=lambda key: expected)
    probe.content = SimpleNamespace(element_info=SimpleNamespace(element=element))
    seq = 2

    def children():
        nonlocal seq
        old = seq
        seq = 3
        return {"logs-status"} | ({"logs-truncated"} if old == 3 else set())

    def description(node):
        if node is probe.content:
            return expected
        if node is probe.select:
            return "daily.log"
        if node is probe.viewport:
            return "跟随中"
        return f"自动读取 00:00:00.000 · 第 {seq} 次"

    probe.children = children
    monkeypatch.setattr(log_probe, "live_description", description)
    monkeypatch.setattr(log_view, "live_description", description)
    with pytest.raises(AssertionError, match="missed refresh"):
        probe.expect("自动读取", number=2, newer_than=1, error=False, full=True)
    data = probe.expect("自动读取", number=3, newer_than=2, error=False, full=True)
    assert data["text"] == expected and data["truncated"] and not data["pending"]


def test_stable_error_without_truncation_is_not_retried(monkeypatch):
    probe = observer(monkeypatch)
    probe.content = object()
    reads = []
    def children():
        reads.append(True)
        return {"logs-status"}
    probe.children = children
    def description(node):
        if node is probe.viewport:
            return "已暂停"
        if node is probe.select:
            return "old.log"
        if node is probe.content:
            return "previous"
        return "自动读取 00:00:00.000 · 第 2 次"
    monkeypatch.setattr(log_probe, "live_description", description)
    monkeypatch.setattr(log_view, "live_description", description)
    monkeypatch.setattr(log_probe, "name", lambda _: "Cannot read")
    with pytest.raises(AssertionError, match="first refresh failed"):
        probe.expect("自动读取", number=2, newer_than=1, error=False, full=True)
    assert len(reads) == 1


def test_control_bound_to_another_window_cannot_supply_same_stamp(monkeypatch):
    probe = observer(monkeypatch)
    probe.nodes["logs-status"].window = 2
    with pytest.raises(AssertionError, match="window changed"):
        probe.sample()
