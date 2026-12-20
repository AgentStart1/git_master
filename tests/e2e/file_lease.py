"""Delay a real open on a fixture-owned file without modifying the application."""
from contextlib import contextmanager
import sys


@contextmanager
def hold_open(path):
    """Yield a bounded wait for a conflicting open. Release it on every exit."""
    if sys.platform == "win32":
        import pywintypes
        import win32con
        import win32event
        import win32file

        handle = win32file.CreateFile(str(path), win32con.GENERIC_READ,
            win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE | win32con.FILE_SHARE_DELETE,
            None, win32con.OPEN_EXISTING, win32con.FILE_FLAG_OVERLAPPED, None)
        request = pywintypes.OVERLAPPED()
        request.hEvent = win32event.CreateEvent(None, True, False, None)
        try:
            # FSCTL_REQUEST_OPLOCK_LEVEL_1. The next opener waits for CloseHandle.
            win32file.DeviceIoControl(handle, 0x90000, None, 0, request)

            def entered():
                assert win32event.WaitForSingleObject(request.hEvent, 10000) == 0, "no conflicting open"
                win32file.GetOverlappedResult(handle, request, False)
            entered.requested = lambda seconds: win32event.WaitForSingleObject(request.hEvent, int(seconds * 1000)) == 0
            yield entered
        finally:
            handle.Close()
            win32event.WaitForSingleObject(request.hEvent, 1000)
    else:
        import fcntl
        import signal
        import threading

        # Two leases can overlap and release out of order. A shared SIGIO
        # handler would acknowledge the wrong file or drop the second event.
        event = threading.Event()
        number = next(n for n in range(signal.SIGRTMIN, signal.SIGRTMAX + 1)
                      if signal.getsignal(n) == signal.SIG_DFL)
        previous = signal.signal(number, lambda *_: event.set())
        try:
            with path.open("rb") as handle:
                fcntl.fcntl(handle, fcntl.F_SETSIG, number)
                fcntl.fcntl(handle, fcntl.F_SETLEASE, fcntl.F_WRLCK)

                def entered():
                    assert event.wait(10), "no conflicting open"
                entered.requested = event.wait
                yield entered
        finally:
            signal.signal(number, previous)


def operation_file(app):
    folder = app.artifacts / "state" / "GitMaster" / "logs"
    matches = [p for p in folder.glob("operations-*.log")
               if f"pid={app.proc.pid} Application started" in p.read_text(encoding="utf-8")]
    assert len(matches) == 1
    return matches[0]
