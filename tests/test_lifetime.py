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
