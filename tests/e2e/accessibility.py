"""Live desktop accessibility clients. Resolve from the process on every observation."""
from dataclasses import dataclass
import re
import sys
import time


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
            return bool(self.native.element_info.element.GetCurrentPropertyValue(30031))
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


def controls(pid, title, *, status_only=False, skip_rows=False):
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
                    if status_only and info.automation_id != "logs-status":
                        continue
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
                        if status_only and item.get_accessible_id() != "logs-status":
                            continue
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
        for item in controls(app.proc.pid, app.window_title):
            value = (item.native.element_info.automation_id if sys.platform == "win32"
                     else item.native.get_accessible_id())
            if value == key:
                return item
    return wait_for(lookup, description=key)


def snapshot(pid, title, expected_window=None, probe=None):
    """Read one window without activating it or reusing a previous frame."""
    if sys.platform == "win32":
        from comtypes import COMError
        try:
            return _snapshot(pid, title, expected_window, probe)
        except COMError as error:
            # A virtualized row can disappear after enumeration but before
            # reading its properties. Discard the whole frame, never merge it.
            if error.hresult != -2147220991:  # UIA_E_ELEMENTNOTAVAILABLE
                raise
            raise OSError("UIA element removed during snapshot") from error
    return _snapshot(pid, title, expected_window, probe)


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


def _log_stamp(pid, title):
    status = next(controls(pid, title, status_only=True), None)
    if status is None:
        return None
    return status.window, _description(status.native)


def _snapshot(pid, title, expected_window=None, probe=None):
    if title == "Git Master":
        return _read_tree(pid, title)

    # The provider enumerates children before reading their live properties.
    # Bracket the entire enumeration, including the optional truncation notice.
    window = expected_window
    for attempt in range(3):
        started = time.perf_counter()
        before = probe.stamp() if probe else _log_stamp(pid, title)
        if before is None:
            assert expected_window is None, "bound log window unavailable"
            return None
        if window is None:
            window = before[0]
        assert before[0] == window, "log window changed between attempts"
        tree = _read_tree(pid, title, window)
        after = probe.stamp() if probe else _log_stamp(pid, title)
        if after is None:
            assert expected_window is None, "bound log window disappeared"
            return None
        assert after[0] == window, "log window changed during collection"
        if tree is None:
            return None
        if before[1] == tree["state"]["refresh"] == after[1]:
            tree["state"]["retries"] = attempt
            return tree
        if probe:
            probe.record("discard", stage="diagnostic-tree", reason="refresh changed",
                         stamps=[before[1], tree["state"]["refresh"], after[1]],
                         duration_ms=round((time.perf_counter() - started) * 1000, 2))
    raise AssertionError("log refresh crossed three consecutive collections")


def _read_tree(pid, title, window_id=None):
    is_main = title == "Git Master"
    state = {"path": None} if is_main else {}
    root = {"id": "root" if is_main else "logs-root", "children": [], "state": state}
    by_id = {}
    containers = {}
    for control in controls(pid, title):
        if not is_main:
            assert control.window == window_id, "mixed log windows"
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
        if key == "logs-content":
            if sys.platform == "win32":
                node["text"] = info.element.GetCurrentPropertyValue(30045) or ""
            else:
                node["text"] = description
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
    window = by_id.get("workspace" if is_main else "logs-window")
    if not window or not window["bounds"]:
        return None
    root["bounds"] = window["bounds"]
    if not root["children"]:
        return None
    if is_main and "status-message" not in by_id:
        return None
    if not is_main:
        assert "logs-status" in by_id, "missing log refresh status"
        state["refresh"] = by_id["logs-status"]["description"]
        state["completed"] = revision(state["refresh"]) is not None
        return finish_log_tree(root, by_id)
    return root


def finish_log_tree(root, by_id):
    state = root["state"]
    if "logs-content" in by_id:
        panel = by_id["logs-content"]
        viewport = by_id.get("logs-viewport", {}).get("bounds")
        rows = sorted((v for k, v in by_id.items() if k.startswith("logs-row-") and v["bounds"]),
                      key=lambda item: item["bounds"]["y"])
        if viewport:
            top = viewport["y"]
            bottom = top + viewport["height"]
            anchors = set()
            for row in rows:
                bounds = row["bounds"]
                y, end = bounds["y"], bounds["y"] + bounds["height"]
                index = int(row["id"].split("-")[-1])
                if row["description"] == "日志末尾":
                    root["children"].append(dict(row, id="logs-end"))
                for name, visible in (("logs-top-row", end > top and y < bottom),
                                      ("logs-visible-anchor", y >= top and end <= bottom)):
                    if visible and name not in anchors:
                        anchors.add(name)
                        root["children"].append(dict(row, id=name, state={"index": index}))
        error = by_id.get("logs-status", {}).get("text", "")
        if "Cannot read" in error:
            root["children"].append(dict(by_id["logs-status"], id="logs-refresh-error"))
        path = by_id.get("logs-select", {}).get("description") or None
        root["children"].append({"id": "logs-panel", "state": {
            "refresh": state["refresh"], "completed": state["completed"],
            "display_rows": sum(max(1, (len(line) + 511) // 512) for line in panel["text"].split("\n")),
            "painted_rows": by_id.get("logs-viewport", {}).get("painted_rows", len(rows)),
            "pending": by_id.get("logs-viewport", {}).get("description") == "有待显示的更新",
            "refresh_error": error if "Cannot read" in error else None,
            "truncated": "logs-truncated" in by_id,
            "path": path, "phase": "ready" if path else "loading",
            "following": by_id["logs-follow"]["text"] == "暂停跟随"}})
    return root
