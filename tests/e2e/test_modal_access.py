"""System-level input must stay in the active dialog."""
import sys
import pytest
from accessibility import control, controls
from driver import find, git, make_repo, wait_for, walk
from test_accessibility import activate
from test_failure_recovery import branching_repo


def expand(item):
    if sys.platform == "win32":
        item.native.iface_expand_collapse.Expand()
    else:
        item.invoke()


def focus_id(app):
    return next((n["id"] for n in walk(app.tree()) if n.get("focused")), None)


@pytest.mark.p0
@pytest.mark.parametrize("blocked", [False, True])
def test_modal_isolation(app_factory, isolated_git, blocked):
    import pyautogui
    if blocked:
        root, repo = branching_repo(isolated_git)
    else:
        root = isolated_git / "workspace"
        repo = make_repo(root / "project")
        git(repo, "branch", "feature")
    before = git(repo, "rev-parse", "feature")
    app = app_factory(root)
    app.select(0, repo)
    app.tab("log")
    activate(app)
    menu, search = control(app, "workspace-menu"), control(app, "repo-search")
    app.click("log-delete-feature")
    dialog = "blocked-dialog" if blocked else "confirmation"
    cancel, approve = (("blocked-close", "blocked-recover") if blocked else
                       ("confirmation-answer-0", "confirmation-answer-1"))
    app.wait(lambda t: find(t, dialog), dialog)
    observed = [focus_id(app)]
    pyautogui.hotkey("ctrl", "k")
    assert focus_id(app) == cancel
    assert not app.node("repo-search") and not app.node("workspace-menu")
    pyautogui.hotkey("shift", "tab")
    assert focus_id(app) == approve
    pyautogui.press("right")
    assert focus_id(app) == cancel
    pyautogui.press("tab")
    observed.append(focus_id(app))
    pyautogui.press("left")
    observed.append(focus_id(app))
    # Exercise providers acquired before the dialog appeared.
    for action in (lambda: expand(menu), search.focus):
        try:
            action()
        except Exception as exc:
            if sys.platform == "win32":
                from comtypes import COMError
                from pywinauto.uia_defines import NoPatternInterfaceError
                assert isinstance(exc, (COMError, NoPatternInterfaceError)), type(exc)
            else:
                from gi.repository import GLib
                assert isinstance(exc, (GLib.Error, AssertionError))
        observed.append(focus_id(app))
    pyautogui.hotkey("ctrl", "k")
    pyautogui.press("x")
    observed.append(focus_id(app))
    opened = bool(find(app.tree(), "workspace-menu-popup"))
    assert observed == [cancel, approve, cancel, cancel, cancel, cancel]
    assert not opened
    pyautogui.press("esc")
    app.wait(lambda t: not find(t, dialog), "dismissed")
    assert not find(app.tree(), "workspace-menu-popup")
    assert focus_id(app) == "checkout-branches"
    assert find(app.tree(), "repo-0")
    assert git(repo, "rev-parse", "feature") == before


def test_menu_keys_and_disabled_actions(app_factory, isolated_git):
    import pyautogui
    app = app_factory(isolated_git)
    activate(app)
    control(app, "repo-search").focus()
    expand(control(app, "workspace-menu"))
    app.wait(lambda t: find(t, "open-logs-btn"), "opened")
    first = focus_id(app)
    disabled = [control(app, key) for key in ("fetch-all-btn", "switch-all-main-btn")]
    assert all(not x.enabled and not x.can_activate for x in disabled)
    assert first == "change-dir-btn"
    pyautogui.press("down")
    assert focus_id(app) == "open-logs-btn"
    pyautogui.press("up")
    assert focus_id(app) == first
    pyautogui.press("down")
    pyautogui.press("enter")
    wait_for(lambda: any(controls(app.proc.pid, "Git Master · 操作日志")), description="logs")
    assert not find(app.tree(), "workspace-menu-popup")
    assert len([c for c in controls(app.proc.pid, "Git Master · 操作日志")
                if c.name == "关闭日志窗口"]) == 1


@pytest.mark.p1
@pytest.mark.parametrize("key", ["enter", "space"])
def test_menu_release_executes_one_fetch(app_factory, isolated_git, monkeypatch, key):
    import json
    import pyautogui
    from driver import commit_all, status
    from test_sync import remote_fixture

    root, repo, _, seed = remote_fixture(isolated_git)
    original = git(repo, "rev-parse", "origin/main")
    commit_all(seed, "incoming commit")
    git(seed, "push", "origin", "main")
    incoming = git(seed, "rev-parse", "HEAD")
    trace = isolated_git / "fetch.jsonl"
    monkeypatch.setenv("GIT_TRACE2_EVENT", trace.as_posix())
    app = app_factory(root)
    activate(app)
    expand(control(app, "workspace-menu"))
    wait_for(lambda: focus_id(app) == "change-dir-btn", description="first menu action")
    pyautogui.press("down")
    assert focus_id(app) == "fetch-all-btn"
    revision = app.tree()["state"]["status_revision"]
    pyautogui.keyDown(key)
    try:
        assert focus_id(app) == "fetch-all-btn"
        assert git(repo, "rev-parse", "origin/main") == original
    finally:
        pyautogui.keyUp(key)
    tree = app.wait_completion(revision)
    assert "Fetch All: 1 succeeded" in status(tree)
    assert not find(tree, "workspace-menu-popup")
    assert git(repo, "rev-parse", "origin/main") == incoming
    commands = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    assert sum(c.get("event") == "cmd_name" and c.get("name") == "fetch" for c in commands) == 1


@pytest.mark.p1
def test_disabled_worktree_and_remote_actions(app_factory, isolated_git):
    from test_sync import remote_fixture

    root, repo, _, _ = remote_fixture(isolated_git)
    git(repo, "checkout", "--detach")
    app = app_factory(root)
    app.select(0, repo)
    app.tab("stash")
    app.wait(app.idle, "stash loading finished")
    save = control(app, "stash-save")
    assert not save.enabled and not save.can_activate
    app.tab("log")
    fetch = control(app, "log-remote-origin-fetch")
    assert fetch.enabled and fetch.can_activate
    for name in ("pull", "push", "reset"):
        if name == "reset":
            app.click("remote-more-origin")
        button = control(app, f"log-remote-origin-{name}")
        assert not button.enabled and not button.can_activate
