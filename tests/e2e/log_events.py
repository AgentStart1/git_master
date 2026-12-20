"""A notification wakes the sampler. A payload alone never proves a read error."""
import sys
import threading
import time
from collections import deque

from accessibility import revision


def subscribe(probe):
    wake = threading.Event()
    status = probe.status

    def received(prop, payload, stamp, name):
        probe.record("notification", prop=prop, payload=revision(str(getattr(payload, "value", payload))),
                     live=revision(stamp or ""), error="Cannot read" in (name or ""))
        wake.set()

    if sys.platform == "win32":
        import ctypes
        import comtypes
        from pywinauto.uia_defines import IUIA
        from concurrent.futures import ThreadPoolExecutor
        from comtypes.client import CreateObject

        dll = IUIA().UIA_dll
        hwnd, _ = probe.logs.expected_window
        runtime_id = tuple(status.element_info.element.GetRuntimeId())

        class Handler(comtypes.COMObject):
            _com_interfaces_ = [dll.IUIAutomationPropertyChangedEventHandler]

            def HandlePropertyChangedEvent(self, sender, prop, value):
                if tuple(sender.GetRuntimeId()) == runtime_id:
                    received(prop, value, sender.GetCurrentPropertyValue(30159), sender.CurrentName)
                return 0

        def listen():
            # Add and remove the handler in one MTA, independent of desktop input.
            comtypes.CoInitializeEx(0)
            ui = CreateObject(dll.CUIAutomation, interface=dll.IUIAutomation)
            root = ui.ElementFromHandle(hwnd)
            handler = Handler()
            props = (ctypes.c_int * 3)(30005, 30013, 30159)
            ui.AddPropertyChangedEventHandlerNativeArray(root, 7, None, handler, props, len(props))

            def remove():
                ui.RemovePropertyChangedEventHandler(root, handler)
                comtypes.CoUninitialize()
            return remove

        pool = probe.logs.listeners.enter_context(ThreadPoolExecutor(max_workers=1))
        remove = pool.submit(listen).result(timeout=5)
        probe.logs.listeners.callback(lambda: pool.submit(remove).result(timeout=5))
    else:
        import pyatspi
        from gi.repository import GLib
        wake = AtspiPump(probe, pyatspi.Registry, GLib.MainContext.default())
        probe.logs.listeners.callback(wake.close)
    probe.record("subscribed", platform=sys.platform)
    return wake


class AtspiPump:
    """Run the default GLib context only between samples on the test thread."""

    kinds = ("object:property-change:accessible-description", "object:property-change:accessible-name")

    def __init__(self, probe, registry, context):
        assert threading.current_thread() is threading.main_thread()
        self.probe = probe
        self.registry = registry
        self.context = context
        self.inbox = deque()
        self.active = True
        self.callback = self.changed
        self.registry.registerEventListener(self.callback, *self.kinds)

    def changed(self, event):
        # Synchronous AT-SPI calls can themselves dispatch signals. Never query
        # the source here, even for diagnostics. The bound proxy identifies it.
        if self.active and event.source == self.probe.status:
            payload = event.any_data
            self.inbox.append((time.perf_counter(), str(event.type),
                               revision(payload) if isinstance(payload, str) else None))

    def pump(self):
        assert threading.current_thread() is threading.main_thread() and self.active
        deadline = time.perf_counter() + 0.003
        for _ in range(16):
            if self.inbox or time.perf_counter() >= deadline or not self.context.iteration(False):
                break
        notified = bool(self.inbox)
        while self.inbox:
            when, prop, payload = self.inbox.popleft()
            self.probe.record("notification", prop=prop, payload=payload,
                              received_ms=round((when - self.probe.start) * 1000, 2))
        return notified

    def wait(self, timeout):
        deadline = time.perf_counter() + timeout
        while not self.pump():
            left = deadline - time.perf_counter()
            if left <= 0:
                return
            time.sleep(min(0.002, left))

    def close(self):
        assert threading.current_thread() is threading.main_thread()
        if not self.active:
            return
        self.active = False
        try:
            self.probe.call("listener", "deregister", lambda: self.registry.deregisterEventListener(
                self.callback, *self.kinds))
        finally:
            self.inbox.clear()
        self.probe.record("unsubscribed")
