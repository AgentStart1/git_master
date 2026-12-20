"""A notification wakes the sampler. A payload alone never proves a read error."""
import sys
import threading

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
        loop = GLib.MainLoop()

        def changed(event):
            if event.source == status:
                status.clear_cache()
                received(str(event.type), event.any_data, status.description, status.name)

        kinds = ("object:property-change:accessible-description", "object:property-change:accessible-name")
        pyatspi.Registry.registerEventListener(changed, *kinds)
        thread = threading.Thread(target=loop.run, daemon=True)
        thread.start()

        def close():
            pyatspi.Registry.deregisterEventListener(changed, *kinds)
            loop.quit()
            thread.join(timeout=3)
            assert not thread.is_alive(), "AT-SPI listener did not exit"

        probe.logs.listeners.callback(close)
    probe.record("subscribed", platform=sys.platform)
    return wake
