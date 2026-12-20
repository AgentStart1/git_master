"""Live desktop accessibility clients. Resolve from the process on every observation."""
from dataclasses import dataclass
import re
import sys


@dataclass
class Control:
    role: str
    name: str
    bounds: tuple[int, int, int, int]
    focused: bool
    native: object
    parent: object = None
    window: object = None

    def live_bounds(self):
        """Re-read desktop coordinates after a move, without enumerating a new tree."""
        if sys.platform == "win32":
            rect = self.native.element_info.element.CurrentBoundingRectangle
            return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top
        import pyatspi
        rect = self.native.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
        return rect.x, rect.y, rect.width, rect.height

    @property
    def enabled(self):
        if sys.platform == "win32":
            return bool(self.native.element_info.element.CurrentIsEnabled)
        import pyatspi
        return self.native.getState().contains(pyatspi.STATE_ENABLED)

    @property
    def can_activate(self):
        if sys.platform == "win32":
            element = self.native.element_info.element
            # AccessKit exposes aria-toggled buttons via Toggle, ordinary buttons via Invoke.
            return bool(element.GetCurrentPropertyValue(30031) or element.GetCurrentPropertyValue(30041))
        return "Action" in self.native.get_interfaces() and self.native.queryAction().nActions > 0

    def focus(self):
        if sys.platform == "win32":
            self.native.element_info.element.SetFocus()
        else:
            assert self.native.queryComponent().grabFocus()

    def invoke(self):
        if sys.platform == "win32":
            self.native.iface_invoke.Invoke()
        else:
            actions = self.native.queryAction()
            for index in range(actions.nActions):
                if actions.getName(index).lower() in ("click", "press", "activate"):
                    assert actions.doAction(index)
                    return
            raise AssertionError(f"No activation action on {self.name}")


def controls(pid, title, *, skip_rows=False):
    if sys.platform == "win32":
        from pywinauto import Desktop
        from comtypes import COMError
        try:
            windows = Desktop(backend="uia").windows(process=pid, title=title)
            for window in windows:
                if window.window_text() != title:
                    continue
                identity = None
                if title != "Git Master":
                    identity = (window.handle, tuple(window.element_info.element.GetRuntimeId()))
                stack = [(item, None) for item in reversed(window.children())]
                while stack:
                    item, parent = stack.pop()
                    if not skip_rows or item.element_info.automation_id != "logs-viewport":
                        stack.extend((child, item) for child in reversed(item.children()))
                    info = item.element_info
                    rect = info.rectangle
                    yield Control(info.control_type, info.name,
                                  (rect.left, rect.top, rect.width(), rect.height()),
                                  bool(info.element.CurrentHasKeyboardFocus), item, parent, identity)
        except COMError as error:
            raise OSError("UIA element changed while reading") from error
    else:
        import pyatspi
        from gi.repository import GLib
        try:
            for app in pyatspi.Registry.getDesktop(0):
                if app is None or app.get_process_id() != pid:
                    continue
                for window in app:
                    if window is None or window.name != title:
                        continue
                    stack = [(item, None) for item in reversed(list(window))]
                    while stack:
                        item, parent = stack.pop()
                        if item is None or item.getState().contains(pyatspi.STATE_DEFUNCT):
                            continue
                        if skip_rows:
                            item.clear_cache()
                        if not skip_rows or item.get_accessible_id() != "logs-viewport":
                            stack.extend((child, item) for child in reversed(list(item)))
                        if "Component" not in item.get_interfaces():
                            continue
                        rect = item.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                        yield Control(item.getRoleName(), item.name,
                                      (rect.x, rect.y, rect.width, rect.height),
                                      item.getState().contains(pyatspi.STATE_FOCUSED), item, parent, window)
        except GLib.Error as error:
            raise OSError("AT-SPI element changed while reading") from error


def control(app, key):
    from driver import wait_for

    def lookup():
        for item in controls(app.proc.pid, app.window_title, skip_rows=key.startswith("logs-")):
            value = (item.native.element_info.automation_id if sys.platform == "win32"
                     else item.native.get_accessible_id())
            if value == key:
                return item
    return wait_for(lookup, description=key)


def snapshot(pid, title):
    """Read one window without activating it or reusing a previous frame."""
    if sys.platform == "win32":
        from comtypes import COMError
        try:
            return _read_tree(pid, title)
        except COMError as error:
            # A virtualized row can disappear after enumeration but before
            # reading its properties. Discard the whole frame, never merge it.
            if error.hresult != -2147220991:  # UIA_E_ELEMENTNOTAVAILABLE
                raise
            raise OSError("UIA element removed during snapshot") from error
    return _read_tree(pid, title)


def revision(stamp):
    match = re.fullmatch(r"(自动读取|手动刷新) [0-9:.]+ · 第 ([0-9]+) 次", stamp)
    if match:
        return match[1], int(match[2])


def _description(native):
    if sys.platform == "win32":
        element = native.element_info.element
        return element.CurrentHelpText or element.GetCurrentPropertyValue(30159) or ""
    return native.description or ""


def live_description(item):
    if sys.platform != "win32":
        import pyatspi
        item.clear_cache()
        assert not item.getState().contains(pyatspi.STATE_DEFUNCT), "defunct log node"
    return _description(item)


def _read_tree(pid, title):
    assert title == "Git Master"
    state = {"path": None}
    root = {"id": "root", "children": [], "state": state}
    by_id = {}
    containers = {}
    for control in controls(pid, title):
        native = control.native
        description = _description(native)
        if sys.platform == "win32":
            info = native.element_info
            key = info.automation_id or ""
            selected = info.element.GetCurrentPropertyValue(30079) is True
        else:
            key = native.get_accessible_id() or ""
            import pyatspi
            selected = native.getState().contains(pyatspi.STATE_SELECTED)
        x, y, width, height = control.bounds
        container = containers.get(control.parent, root)
        if not key and not control.name:
            containers[native] = container
            continue
        node = {"id": key, "text": control.name or "", "node_type": control.role,
                "interactive": control.role.lower() in {"button", "push button", "toggle button", "tabitem", "page tab", "menuitem", "menu item", "listitem", "list item", "edit", "entry", "text"},
                "description": description, "focused": control.focused, "selected": selected,
                "bounds": dict(x=x, y=y, width=width, height=height) if min(width, height) > 0 else None}
        if node["interactive"] and not control.enabled:
            node["interactive"] = False
        if key in ("workspace", "main-content") and description:
            state["path"] = description
        if key == "commit-details":
            node["text"] = description
        if key == "log-branch-picker":
            state["display_branches"] = description.split(", ") if description else []
        if key in ("theme-light", "theme-dark"):
            toggled = (info.element.GetCurrentPropertyValue(30086) == 1 if sys.platform == "win32"
                       else native.getState().contains(pyatspi.STATE_PRESSED)
                       or native.getState().contains(pyatspi.STATE_CHECKED))
            if toggled:
                state["theme"] = key.removeprefix("theme-")
        if key == "status-message":
            match = re.fullmatch(r"(进行中|空闲) · 通知 (\d+) · (.*)", control.name)
            if match:
                summary = match[3]
                state.update(status_revision=int(match[2]), busy=match[1] == "进行中",
                             scanning=summary.startswith("Scanning workspace"),
                             loading_detail=summary.startswith("正在读取仓库"),
                             worktree_loading=summary.startswith("正在读取变更"))
                node["text"] = description or summary

        elif key.startswith("tab-") and selected:
            state["tab"] = key[4:]
        elif re.fullmatch(r"repo-\d+(-submodule-\d+)?", key) and selected:
            state["path"] = None if control.name.endswith("· 未初始化") else description
        elif key.startswith("change-diff-"):
            node["state"] = dict(index=int(key.split("-")[-1]), path=control.name.partition(" ")[2])
        elif key.startswith("diff-row-"):
            kind = description.split(" ")[0]
            node["node_type"] = {"新增": "diff-added", "删除": "diff-removed",
                                 "分区": "diff-section"}.get(kind, "diff-line")
            number = re.search(r"第(\d+)行", description)
            if number:
                field = "new_line" if kind == "新增" else "old_line"
                node["state"] = {field: int(number[1]), "highlights": description.split(" · 变更 ")[1:]}
        elif key.startswith("commit-node-"):
            node["node_type"] = "commit-node"
        if key:
            by_id[key] = node
        container.setdefault("children", []).append(node)
        containers[native] = node
    window = by_id.get("workspace")
    if not window or not window["bounds"]:
        return None
    root["bounds"] = window["bounds"]
    if not root["children"]:
        return None
    if "status-message" not in by_id:
        return None
    return root
