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
        self._missing_since = None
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
            now = time.monotonic()
            if window_alive is not False:
                self._missing_since = None
            elif self._missing_since is None:
                self._missing_since = now
            if self._connections or window_alive:
                return False
            if self._leaving:
                # Reload may close the old connection before the new one opens.
                return now - self._last > 2
            if self._missing_since is not None:
                # Allow Edge to replace its HWND, even after a long silent period.
                return now - max(self._last, self._missing_since) > 6
            # With a forwarded launch we cannot observe the actual window. A
            # dropped stream alone is not a close signal. Allow heartbeat retries.
            return now - self._last > (60 if self._seen else 90)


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
        if self._process.poll() is not None:
            # A short-lived launcher may have forwarded the URL to another PID.
            return False if self._handle is not None else None
        if self._handle is not None and self._owns(self._handle):
            return True  # A minimized window retains its handle.
        handle = self._find_window()
        if handle is not None:
            self._handle = handle
            return True
        # Do not cache a negative result. A replacement window can appear later.
        return False if self._handle is not None else None

    def _find_window(self):
        import ctypes

        result = None

        @self._callback
        def find(handle, unused):
            nonlocal result
            if self._owns(handle) and self._user.IsWindowVisible(handle):
                title = ctypes.create_unicode_buffer(256)
                self._user.GetWindowTextW(handle, title, len(title))
                if "留颜" in title.value and "FaceKeeper" in title.value:
                    result = handle
                    return False
            return True

        self._user.EnumWindows(find, 0)
        return result
