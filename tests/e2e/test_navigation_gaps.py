"""Core read, refresh and graph interactions missing from the first E2E suite."""
import pytest
from driver import find, git, make_repo, text


@pytest.mark.p1
def test_empty_workspace_rejects_native_batch_clicks(app_factory, isolated_git):
    empty = isolated_git / "empty"
    empty.mkdir()
    app = app_factory(empty)
    assert not find(app.tree(), "repo-0")
    import pyautogui
    app.click("workspace-menu")
    for key in ("fetch-all-btn", "switch-all-main-btn"):
        assert not app.node(key)["interactive"]
        pyautogui.click(*app.point(key, scroll=True))
        assert not app.node("confirmation")
        assert app.node("workspace-menu-popup")
    pyautogui.press("esc")
    assert app.idle(app.tree())
    app.close()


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
