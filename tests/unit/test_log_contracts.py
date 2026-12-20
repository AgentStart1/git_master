"""Independent expectations for the first completion and painted viewport."""
import pytest
from test_log_rotation import assert_result
from test_logs import tail_inside


@pytest.mark.parametrize("scale", [1, 1.25, 1.5, 1.75, 2])
def test_physical_tail_rounding_and_minimum_visible_height(scale):
    viewport = dict(y=30, height=100 * scale)
    row = dict(y=30 + 80 * scale, height=20 * scale)
    assert tail_inside(viewport, row, scale, 19.2)
    assert not tail_inside(viewport, dict(y=row["y"], height=21 * scale), scale)
    row["height"] += 1
    assert tail_inside(viewport, row, scale) == (scale == 2)
    row["height"] += 1
    assert not tail_inside(viewport, row, scale)
    row.update(y=30, height=19 * scale)
    assert tail_inside(viewport, row, scale)
    assert not tail_inside(viewport, row, scale, 19.2)


def test_175_percent_equal_and_overflow_edges():
    assert tail_inside(dict(y=464, height=454), dict(y=873, height=45), 1.75)
    assert not tail_inside(dict(y=464, height=460), dict(y=471, height=454), 1.75)


def test_one_device_pixel_beyond_the_real_clip_is_rejected():
    viewport = dict(y=331, height=378)
    assert tail_inside(viewport, dict(y=549, height=160), 1.25)
    assert not tail_inside(viewport, dict(y=549, height=161), 1.25)


@pytest.mark.parametrize("wrong", [
    dict(path="other"), dict(text="new"), dict(truncated=False), dict(pending=False), dict(error=True),
])
def test_wrong_paused_first_result_rejected_even_if_next_is_correct(tmp_path, wrong):
    path = tmp_path / "old.log"
    good = dict(path=str(path), text="old", truncated=True, pending=True, error=False)
    with pytest.raises(AssertionError):
        assert_result({**good, **wrong}, path, "old", truncated=True, pending=True)
    assert_result(good, path, "old", truncated=True, pending=True)


@pytest.mark.parametrize("patterns", [set(), {30031}, {30041}])
def test_native_button_action_requires_invoke_or_toggle(monkeypatch, patterns):
    from types import SimpleNamespace
    import accessibility
    monkeypatch.setattr(accessibility, "sys", SimpleNamespace(platform="win32"))
    element = SimpleNamespace(GetCurrentPropertyValue=lambda prop: prop in patterns)
    node = SimpleNamespace(element_info=SimpleNamespace(element=element))
    control = accessibility.Control("Button", "", (), False, node)
    assert control.can_activate == bool(patterns)
