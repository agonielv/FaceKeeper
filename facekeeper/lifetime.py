"""Tie the local service to an open window, independent of page timer throttling."""

import threading
import time
from contextlib import contextmanager


class WindowLifetime:
    """A live stream keeps a page open even when Edge stops running JavaScript."""

    def __init__(self):
        self._lock = threading.Lock()
        self._connections = 0
        self._last = time.monotonic()
        self._seen = False
        self._leaving = False

    def touch(self, *, leaving=False):
        with self._lock:
            self._last = time.monotonic()
            self._leaving = leaving

    @contextmanager
    def connected(self):
        with self._lock:
            self._connections += 1
            self._seen = True
            self._leaving = False
        try:
            yield
        finally:
            with self._lock:
                self._connections -= 1
                self._last = time.monotonic()

    def expired(self, window_alive=None):
        with self._lock:
            if self._connections or window_alive:
                return False
            # Reload may close the old connection before the new one opens.
            if self._leaving or window_alive is False:
                grace = 2
            elif self._seen:
                grace = 6
            else:
                grace = 90  # first launch, or a browser without EventSource
            return time.monotonic() - self._last > grace


class EdgeWindow:
    """Observe our Edge app window only. Edge can keep running after it closes."""

    def __init__(self, process):
        import ctypes
        from ctypes import wintypes

        self._process = process
        self._handle = None
        self._user = ctypes.WinDLL("user32", use_last_error=True)
        self._user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self._user.IsWindowVisible.argtypes = [wintypes.HWND]
        self._user.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self._callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        self._user.EnumWindows.argtypes = [self._callback, wintypes.LPARAM]

    def _owns(self, handle):
        import ctypes
        from ctypes import wintypes

        pid = wintypes.DWORD()
        self._user.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        return pid.value == self._process.pid

    def alive(self):
        import ctypes

        if self._handle is not None:
            # Minimized windows still have a valid handle.
            return self._process.poll() is None and self._owns(self._handle)
        if self._process.poll() is not None:
            return None  # Edge forwarded the launch to an existing browser.

        @self._callback
        def find(handle, unused):
            if self._owns(handle) and self._user.IsWindowVisible(handle):
                title = ctypes.create_unicode_buffer(256)
                self._user.GetWindowTextW(handle, title, len(title))
                if "留颜" in title.value and "FaceKeeper" in title.value:
                    self._handle = handle
                    return False
            return True

        self._user.EnumWindows(find, 0)
        return True if self._handle is not None else None
