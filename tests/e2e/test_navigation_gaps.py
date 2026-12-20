"""Core read, refresh and graph interactions missing from the first E2E suite."""
import json
from pathlib import Path
import time

import pytest
from accessibility import control
from driver import find, git, make_repo, text


BATCH = ("fetch-all-btn", "switch-all-main-btn")


def batch_ready(tree, record):
    popup = find(tree, "workspace-menu-popup")
    present = [key for key in BATCH if (find(popup or {}, key) or {}).get("bounds")]
    expanded = bool(popup and popup.get("bounds"))
    record(expanded, present)
    return expanded and len(present) == len(BATCH)


def empty_folder(parent, long_path):
    if long_path:
        parent = parent / ("nested-" * 12)
    empty = parent / "empty"
    empty.mkdir(parents=True)
    return empty


@pytest.mark.p1
@pytest.mark.parametrize("long_path", [False, True], ids=["short", "long"])
def test_empty_workspace_rejects_native_batch_clicks(app_factory, isolated_git, long_path):
    import pyautogui
    folder = empty_folder(isolated_git, long_path)
    app = app_factory(folder)
    before = app.wait(lambda t: find(t, "empty-path") and find(t, "empty-count"), "empty heading")
    path = find(before, "empty-path")["text"]
    assert path and Path(path).is_absolute() and Path(path).resolve() == folder.resolve()
    assert find(before, "empty-count")["text"] == "0 个仓库"
    assert not find(before, "repo-0")
    revision = before["state"]["status_revision"]
    start = time.monotonic()

    def record(expanded, present):
        with (app.artifacts / "batch-menu.jsonl").open("a", encoding="utf8") as out:
            print(json.dumps(dict(ms=round((time.monotonic() - start) * 1000), expanded=expanded,
                                  present=present, stage=stage)), file=out)

    def unchanged(tree):
        assert not find(tree, "confirmation") and not find(tree, "repo-0")
        assert app.idle(tree) and tree["state"]["status_revision"] == revision

    stage = "opening"
    app.click("workspace-menu")
    tree = app.wait(lambda t: batch_ready(t, record), "expanded workspace menu and both batch items")
    for key in BATCH:
        stage = key
        popup = find(tree, "workspace-menu-popup")
        assert not find(popup, key)["interactive"], key
        button = control(app, key)
        assert not button.enabled and not button.can_activate, key
        pyautogui.click(*app.screen_point(key, button.live_bounds()))
        tree = app.tree()
        unchanged(tree)
        assert batch_ready(tree, record), key
    pyautogui.press("esc")
    tree = app.wait(lambda t: not find(t, "workspace-menu-popup")
                    and find(t, "workspace-menu")["focused"], "dismissal and trigger focus")
    unchanged(tree)


@pytest.mark.p1
def test_narrow_empty_workspace_keeps_count_and_full_path(app_factory, isolated_git):
    import pyautogui
    folder = empty_folder(isolated_git, True)
    app = app_factory(folder)
    app.resize_client(960, 640)
    scale = app.scale()
    tree = app.wait(lambda t: abs(t["bounds"]["width"] - 960 * scale) <= 1 and
                    all((find(t, k) or {}).get("bounds") for k in ("empty-path", "empty-count")),
                    "narrow empty workspace heading")
    path, count = find(tree, "empty-path"), find(tree, "empty-count")
    assert path["text"] and Path(path["text"]).is_absolute()
    assert Path(path["text"]).resolve() == folder.resolve()
    assert count["text"] == "0 个仓库"
    a, b = path["bounds"], count["bounds"]
    x, y, width, height = app.window_geometry()
    assert x <= a["x"] < a["x"] + a["width"] <= b["x"] < b["x"] + b["width"] <= x + width
    assert y <= b["y"] < b["y"] + b["height"] <= y + height
    image = pyautogui.screenshot(region=(x, y, width, height))
    image.save(app.artifacts / "empty-narrow.png")
    left, top = b["x"] - x, b["y"] - y
    ink = image.crop((left, top, left + b["width"], top + b["height"])).convert("L")
    dark, bright = ink.getextrema()
    assert bright - dark > 40, "repository count was not painted"


@pytest.mark.p1
def test_canvas_click_drag_pan_zoom_and_per_repo_view_state(app_factory, isolated_git):
    root = isolated_git / "workspace"
    repo = make_repo(root / "alpha")
    other = make_repo(root / "beta")
    oid = git(repo, "rev-parse", "HEAD").strip()
    node_id = f"commit-node-main-{oid}"
    app = app_factory(root)
    app.select(0, repo)
    app.tab("log")
    app.click("log-view-canvas")
    initial = app.wait(lambda t: find(t, node_id) and find(t, node_id).get("bounds"), "painted canvas node")
    original = find(initial, node_id)["bounds"]
    app.click(node_id)
    app.wait(lambda t: find(t, "commit-details") and oid in text(find(t, "commit-details")), "canvas commit details")
    app.click("close-commit-details")
    app.wait(lambda t: not find(t, "commit-details"), "closed details")
    app.drag(node_id, 35, 30)
    moved = app.wait(lambda t: abs(find(t, node_id)["bounds"]["y"] - original["y"]) > 10, "node drag")
    assert not find(moved, "commit-details"), "drag must not open details"
    before = find(moved, node_id)["bounds"]
    app.drag("commit-canvas", 20, -20, fraction=(0.9, 0.7))
    app.wait(lambda t: abs(find(t, node_id)["bounds"]["y"] - before["y"]) > 5, "background pan")
    app.scroll("commit-canvas", 5)
    zoomed = app.wait(lambda t: abs(find(t, node_id)["bounds"]["width"] - before["width"]) > 2, "wheel zoom")
    saved = find(zoomed, node_id)["bounds"]
    app.select(1, other)
    app.select(0, repo)
    app.tab("log")
    app.click("log-view-canvas")
    restored = find(app.wait(lambda t: find(t, node_id) and find(t, node_id).get("bounds"), "restored canvas"), node_id)["bounds"]
    assert restored == pytest.approx(saved, abs=1)
    assert git(repo, "status", "--porcelain") == ""


@pytest.mark.p1
def test_context_menu_right_click_preserves_selection_and_outside_click_recovers(app_factory, isolated_git):
    root = isolated_git / "workspace"
    first, second = make_repo(root / "alpha"), make_repo(root / "beta")
    app = app_factory(root)
    app.select(0, first)
    app.click("repo-1", button="right")
    app.wait(lambda t: find(t, "context-menu"), "repository context menu")
    for node_id in ("ctx-open-directory", "ctx-open-terminal"):
        assert find(app.tree(), node_id)["interactive"]
    assert app.tree()["state"]["path"] == str(first)
    app.click("repo-0")
    app.wait(lambda t: app.idle(t) and not find(t, "context-menu") and t["state"]["path"] == str(first),
        "dismissed context menu and completed clicked repository reload")
    assert app.tree()["state"]["path"] == str(first)
    app.select(1, second)
