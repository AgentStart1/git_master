"""Canvas references connect independently draggable labels and commits."""
import pytest
from driver import make_repo, git, commit_all, find, text, walk


@pytest.mark.p1
def test_remote_reference_cards_have_connections_that_follow_dragging(app_factory, isolated_git):
    root = isolated_git / "workspace"
    repo = make_repo(root / "project")
    base = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "checkout", "-b", "feature")
    commit_all(repo, "Remote feature tip")
    remote_tip = git(repo, "rev-parse", "HEAD").strip()
    commit_all(repo, "Local unpushed change")
    local_tip = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "remote", "add", "origin", "https://example.invalid/repo.git")
    git(repo, "remote", "add", "backup", "https://example.invalid/backup.git")
    for ref, oid in [("origin/main", base), ("backup/main", base), ("origin/feature", remote_tip)]:
        git(repo, "update-ref", f"refs/remotes/{ref}", oid)
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    app = app_factory(root)
    app.select(0, repo)
    app.tab("log")
    app.click("log-view-canvas")
    canvas = find(app.wait(lambda t: find(t, "commit-canvas"), "canvas"), "commit-canvas")
    references = [n for n in walk(canvas) if n.get("id", "").startswith("commit-node-heads-")]
    for label in ["HEAD", "feature", "origin/feature", "origin/main", "origin/HEAD", "backup/main"]:
        assert any(label in text(n).splitlines() for n in references), f"missing {label}"
    for oid in [local_tip, remote_tip, base]:
        assert painted_route(canvas, oid)
    import pyautogui
    x, y, width, height = app.window_geometry()
    pyautogui.screenshot(region=(x, y, width, height)).save(app.artifacts / "canvas-references.png")
    ref_id = f"commit-node-heads-head:{local_tip}"
    route_before = painted_route(canvas, local_tip)
    app.drag(ref_id, 35, 20)
    def moved(tree):
        route = painted_route(tree, local_tip)
        return route and route[0] != route_before[0] and route[-1] == route_before[-1]
    app.wait(moved, "reference line follows moved card")
    assert not find(app.tree(), "commit-details"), "dragging a reference must not open details"
    assert git(repo, "rev-parse", "HEAD").strip() == local_tip


@pytest.mark.p1
def test_head_is_centered_and_stays_fixed_when_commit_is_dragged(app_factory, isolated_git):
    root = isolated_git / "workspace"
    repo = make_repo(root / "project")
    oid = git(repo, "rev-parse", "HEAD").strip()
    app = app_factory(root)
    app.select(0, repo)
    app.tab("log")
    app.click("log-view-canvas")
    tree = app.wait(lambda t: find(t, "commit-canvas"), "canvas")
    head_id = f"commit-node-heads-head:{oid}"
    commit_id = f"commit-node-main-{oid}"
    head = find(tree, head_id)["bounds"]
    commit = find(tree, commit_id)["bounds"]
    before = painted_route(tree, oid)
    assert before and abs(before[0][1] - before[-1][1]) <= 1
    # The commit card is 236 logical pixels wide, with a 12-pixel gap.
    assert head["x"] - commit["x"] - commit["width"] == pytest.approx(12 * commit["width"] / 236, abs=2)
    assert max(y for _, y in before) - min(y for _, y in before) <= 2
    app.drag(commit_id, -30, 60)
    tree = app.wait(lambda t: (route := painted_route(t, oid)) and route[-1] != before[-1],
                    "reference line follows commit drag")
    moved_head = find(tree, head_id)["bounds"]
    moved_commit = find(tree, commit_id)["bounds"]
    assert moved_head == head
    assert moved_commit["x"] < commit["x"]
    assert moved_commit["y"] > commit["y"]
    assert painted_route(tree, oid)[0] == before[0]
    assert not find(tree, "commit-details"), "dragging a commit must not open details"
    import pyautogui
    x, y, width, height = app.window_geometry()
    pyautogui.screenshot(region=(x, y, width, height)).save(app.artifacts / "independent-head-after-drag.png")


def painted_route(tree, oid):
    """Trace the actual light gray connector between two UIA/AT-SPI card edges."""
    import pyautogui
    from collections import deque

    head = find(tree, f"commit-node-heads-head:{oid}")["bounds"]
    commit = find(tree, f"commit-node-main-{oid}")["bounds"]
    start = (head["x"], head["y"] + head["height"] // 2)
    end = (commit["x"] + commit["width"], commit["y"] + commit["height"] // 2)
    left, top = end[0], min(start[1], end[1]) - 4
    width, height = start[0] - left, abs(end[1] - start[1]) + 9
    assert width > 4
    pixels = pyautogui.screenshot(region=(left, top, width, height)).convert("RGB").load()
    queue = deque([(width - 2, start[1] - top + dy, [start]) for dy in (0, -1, 1)])
    seen = set()
    while queue:
        x, y, path = queue.popleft()
        if (x, y) in seen or not (0 <= x < width and 0 <= y < height):
            continue
        seen.add((x, y))
        rgb = pixels[x, y]
        if max(rgb) - min(rgb) > 20 or min(rgb) < 65:
            continue
        path = path + [(left + x, top + y)]
        if x <= 1 and abs(top + y - end[1]) <= 2:
            return path + [end]
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                queue.append((x + dx, y + dy, path))
    return []
