"""A page can stop its timers while the native window is still open."""

import os
from types import SimpleNamespace

import pytest

from facekeeper import lifetime


def test_idle_and_reload_do_not_close_a_live_window(monkeypatch):
    clock = SimpleNamespace(now=0)
    monkeypatch.setattr(lifetime, "time", SimpleNamespace(monotonic=lambda: clock.now))
    state = lifetime.WindowLifetime()
    with state.connected():
        clock.now += 600
        assert not state.expired()
        state.touch(leaving=True)
    clock.now += 1
    assert not state.expired()
    with state.connected():
        clock.now += 200
        assert not state.expired()
    clock.now += 120
    assert not state.expired(window_alive=True)
    assert state.expired()


def test_close_expires_quickly_without_terminating_another_view(monkeypatch):
    clock = SimpleNamespace(now=0)
    monkeypatch.setattr(lifetime, "time", SimpleNamespace(monotonic=lambda: clock.now))
    state = lifetime.WindowLifetime()
    with state.connected():
        with state.connected():
            state.touch(leaving=True)
        clock.now += 20
        assert not state.expired()
        state.touch(leaving=True)
    clock.now += 3
    assert state.expired()


@pytest.mark.skipif(os.name != "nt", reason="Uses native Windows window handles")
def test_native_monitor_keeps_minimized_window_alive():
    import tkinter as tk

    window = tk.Tk()
    try:
        window.title("留颜 · FaceKeeper")
        window.update()
        monitor = lifetime.EdgeWindow(SimpleNamespace(pid=os.getpid(), poll=lambda: None))
        assert monitor.alive()
        window.iconify()
        window.update()
        assert monitor.alive()
    finally:
        window.destroy()
    assert not monitor.alive()


def test_unknown_window_can_recover_after_losing_stream(monkeypatch):
    clock = SimpleNamespace(now=0)
    monkeypatch.setattr(lifetime, "time", SimpleNamespace(monotonic=lambda: clock.now))
    state = lifetime.WindowLifetime()
    with state.connected():
        pass
    # Edge may pass --app to an existing browser, so its launcher PID is gone.
    # Give the page time to retry even if several heartbeat intervals were missed.
    clock.now = 48
    assert not state.expired(None)
    state.touch()
    clock.now += 48
    assert not state.expired(None)
    clock.now += 20
    assert state.expired(None)


def test_native_window_replacement_and_close(monkeypatch):
    # Exercise the monitor's handle transitions independently of the Win32 API.
    monitor = object.__new__(lifetime.EdgeWindow)
    monitor._process = SimpleNamespace(poll=lambda: None)
    monitor._handle = 101
    current = SimpleNamespace(handle=None)
    monkeypatch.setattr(monitor, "_owns", lambda handle: handle == current.handle)
    monkeypatch.setattr(monitor, "_find_window", lambda: current.handle)
    clock = SimpleNamespace(now=0)
    monkeypatch.setattr(lifetime, "time", SimpleNamespace(monotonic=lambda: clock.now))
    state = lifetime.WindowLifetime()
    assert monitor.alive() is False
    clock.now += 3
    assert not state.expired(monitor.alive())
    current.handle = 202
    assert monitor.alive() is True
    clock.now += 10
    assert not state.expired(monitor.alive())
    current.handle = None
    assert not state.expired(monitor.alive())
    clock.now += 10
    assert state.expired(monitor.alive())


def test_reload_replaces_detached_view_and_explicit_close_stays_fast(monkeypatch):
    clock = SimpleNamespace(now=0)
    monkeypatch.setattr(lifetime, "time", SimpleNamespace(monotonic=lambda: clock.now))
    state = lifetime.WindowLifetime()
    with state.connected():
        state.touch(leaving=True)
    clock.now += 1
    assert not state.expired(None)
    # An authenticated page load cancels a previous detach, even before SSE opens.
    state.touch()
    clock.now += 4
    assert not state.expired(None)
    state.touch(leaving=True)
    clock.now += 3
    assert state.expired(None)
