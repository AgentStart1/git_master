"""Check real AT-SPI coordinates independently against the X server."""
import subprocess
import sys

import pytest

from accessibility import control
from driver import wait_for
from log_probe import LogProbe
from test_logs import open_logs, ready, setup


def move_and_check(app, key, origin):
    import pyatspi
    app.window_geometry()
    subprocess.run(["xdotool", "windowmove", "--sync", str(app.window), *map(str, origin)],
                   check=True, timeout=5)
    wait_for(lambda: app.window_geometry()[:2] == origin, description="X11 client moved")
    node = control(app, key)
    local = node.native.queryComponent().getExtents(pyatspi.WINDOW_COORDS)
    expected = (origin[0] + local.x, origin[1] + local.y, local.width, local.height)
    wait_for(lambda: node.live_bounds() == expected, description="AT-SPI desktop origin")
    assert app.point(key) == app.screen_point(key, expected)


@pytest.mark.p1
@pytest.mark.skipif(sys.platform != "linux", reason="X11 native client coordinates")
def test_x11_bounds_follow_both_windows(app_factory, isolated_git):
    from PIL import Image

    app, repo = setup(app_factory, isolated_git)
    move_and_check(app, "workspace-menu", (22, 32))
    app.select(0, repo)
    logs = open_logs(app)
    ready(logs, "Application started")
    probe = LogProbe(logs)
    move_and_check(logs, "logs-refresh", (43, 56))
    baseline = probe.fresh_auto(error=False)
    probe.click()
    probe.expect("手动刷新", number=baseline + 1, newer_than=baseline, error=False)
    # Exercise the actual failure capture path, including both independently titled windows.
    app.save_failure()
    for target, filename in ((app, "window.png"), (logs, "logs-window.png")):
        with Image.open(app.artifacts / filename) as image:
            assert image.size == target.window_geometry()[2:]
            assert any(lo < hi for lo, hi in image.convert("RGB").getextrema())
