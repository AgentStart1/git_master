"""Exercise system actions independently of pointer hit testing."""
import sys
from accessibility import control, controls
from driver import make_repo, wait_for


def activate(app):
    # The Windows adapter may attach after the initial WM_ACTIVATE.
    # Exercise a real activation transition on our own window before SetFocus.
    if sys.platform == "win32":
        import ctypes
        user = ctypes.windll.user32
        user.ShowWindow(app.window, 6)
        wait_for(lambda: user.IsIconic(app.window), description="minimized")
        user.ShowWindow(app.window, 9)
        app.window_geometry()


def test_system_focus_menu_and_log_reopen(app_factory, isolated_git):
    root = isolated_git / "workspace"
    make_repo(root / "sample")
    app = app_factory(root)
    main = "Git Master"
    logs = "Git Master · 操作日志"

    def lookup(title, name, roles, focused=False):
        def locate():
            return next((c for c in controls(app.proc.pid, title)
                         if c.name == name and c.role.lower() in roles
                         and (not focused or c.focused)
                         and min(c.bounds[2:]) > 0), None)
        return wait_for(locate, description=f"{title} / {name} focused={focused}")

    activate(app)
    search = "搜索仓库（名称 / 路径）"
    fields = {"edit", "entry", "text"}
    buttons = {"button", "push button"}
    lookup(main, search, fields).focus()
    lookup(main, search, fields, focused=True)
    for _ in range(2):
        menu = lookup(main, root.name, buttons)
        if sys.platform == "win32":
            menu.native.iface_expand_collapse.Expand()
        else:
            menu.invoke()
        lookup(main, "操作日志", {"menuitem", "menu item", *buttons}).invoke()
        lookup(logs, "暂停跟随", buttons).invoke()
        lookup(logs, "继续跟随", buttons).invoke()
        lookup(logs, "暂停跟随", buttons)
        lookup(logs, "关闭日志窗口", buttons).invoke()
        wait_for(lambda: not any(controls(app.proc.pid, logs)), description="log controls removed")


def test_system_activation_opens_the_focused_canvas_commit(app_factory, isolated_git):
    from driver import find, git, text

    root = isolated_git / "workspace"
    repo = make_repo(root / "sample")
    oid = git(repo, "rev-parse", "HEAD").strip()
    app = app_factory(root)
    app.select(0, repo)
    app.tab("log")
    app.click("log-view-canvas")

    activate(app)

    key = f"commit-node-main-{oid}"
    for label in ("Fetch", "Pull", "Push"):
        disabled = control(app, f"no-remote-{label}")
        assert not disabled.enabled and not disabled.can_activate, label
    card = control(app, key)
    assert oid[:7] in card.name and "Base commit" in card.name
    assert card.role.lower() in ("button", "push button")
    assert card.enabled and card.can_activate

    def focused():
        if sys.platform == "win32":
            return card.native.element_info.element.CurrentHasKeyboardFocus
        import pyatspi
        # Event delivery and the client's state cache can lag behind grabFocus.
        # Read the same object directly, without walking all preceding controls.
        card.native.clear_cache()
        state = card.native.getState()
        assert not state.contains(pyatspi.STATE_DEFUNCT), "commit was replaced during focus"
        assert state.contains(pyatspi.STATE_FOCUSABLE), "commit is not focusable"
        return state.contains(pyatspi.STATE_FOCUSED)

    app.window_geometry()
    card.focus()
    wait_for(focused, description="system focus on commit")
    card.invoke()
    app.wait(lambda t: oid in text(find(t, "commit-details") or {}), "activated commit identity")
    app.click("close-commit-details")
    app.wait(lambda t: not find(t, "commit-details"), "details closed")
    wait_for(focused, description="focus returned to originating commit")
    assert git(repo, "rev-parse", "HEAD").strip() == oid
