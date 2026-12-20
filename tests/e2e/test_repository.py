from pathlib import Path
import pytest
from driver import commit_all, find, git, make_repo, text, walk


@pytest.mark.p1
def test_submodule_placeholders_own_history_and_initialization(app_factory, isolated_git):
    source = make_repo(isolated_git / "sources" / "lib")
    root = isolated_git / "workspace"
    delta = make_repo(root / "delta")
    epsilon = make_repo(root / "epsilon")
    for repo in (delta, epsilon):
        git(repo, "submodule", "add", str(source), "modules/lib")
        commit_all(repo, "Add submodule")
    git(delta, "submodule", "deinit", "-f", "modules/lib")
    app = app_factory(root)
    app.click("repo-0-toggle")
    tree = app.wait(lambda tree: find(tree, "repo-0-submodule-0"), "expanded uninitialized submodule")
    assert "未初始化" in text(find(tree, "repo-0-submodule-0"))
    app.select(0, delta)
    app.tab("log")
    app.click("log-view-canvas")
    tree = app.wait(lambda tree: find(tree, "commit-canvas"), "parent canvas")
    canvas = find(tree, "commit-canvas")
    assert len([n for n in canvas["children"] if n.get("id","").startswith("canvas-lane-") and n["id"] != "canvas-lane-heads"]) == 2
    assert "引用的提交尚未加载" in text(canvas)
    assert "子模块" in text(canvas) and "HEAD" in text(canvas)
    app.select(1, epsilon)
    app.tab("log")
    app.click("log-view-canvas")
    tree = app.wait(lambda tree: find(tree, "commit-canvas"), "initialized submodule canvas")
    nodes = [n for n in walk(find(tree, "commit-canvas")) if n.get("id", "").startswith("commit-node-submodule:")]
    assert nodes and "Base commit" in "\n".join(text(n) for n in nodes)
    app.click("repo-1-toggle")
    app.click("repo-1-submodule-0")
    module = epsilon / "modules" / "lib"
    app.wait(lambda tree: app.idle(tree) and tree["state"].get("path") and Path(tree["state"]["path"]).resolve() == module.resolve(), "selected submodule")
    app.tab("log")
    app.click("log-view-canvas")
    tree = app.wait(lambda tree: find(tree, "commit-canvas"), "submodule-owned canvas")
    lanes = [n.get("text") for n in find(tree, "commit-canvas")["children"] if n.get("id","").startswith("canvas-lane-") and n["id"] != "canvas-lane-heads"]
    assert lanes == ["lib"]
    assert "Add submodule" not in text(find(tree, "commit-canvas"))
    (module / "tracked.txt").write_text("submodule local edit\n", encoding="utf-8")
    app.tab("change")
    app.change(module, "tracked.txt", "stage")
    app.wait(lambda tree: app.idle(tree) and "已暂存" in text(tree), "submodule staging")
    assert git(module, "diff", "--cached", "--name-only").strip() == "tracked.txt"
    assert git(epsilon, "diff", "--cached", "--name-only") == ""
    app.click("repo-0-submodule-0")
    tree = app.wait(lambda tree: find(tree, "submodule-info-content"), "uninitialized details")
    assert "未初始化" in text(tree)
    app.click("init-submodule-btn")
    app.wait(lambda tree: app.idle(tree) and "Submodule initialized" in text(tree), "submodule initialized")
    app.tab("info")
    app.wait(lambda tree: app.idle(tree) and find(tree, "info-content"), "submodule initialized")
    assert git(delta / "modules" / "lib", "rev-parse", "HEAD").strip() == git(source, "rev-parse", "HEAD").strip()
