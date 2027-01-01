"""Mock pynput at import time so tests never need a display or real keyboard."""
import sys
from unittest.mock import MagicMock

import pytest

pynput_mock = MagicMock()
sys.modules["pynput"] = pynput_mock
sys.modules["pynput.keyboard"] = pynput_mock.keyboard
sys.modules["pynput.mouse"] = pynput_mock.mouse


@pytest.fixture(autouse=True)
def no_real_windows(monkeypatch):
    """Whatever window is focused on this PC must not matter, and tests must not claim
    the real emergency kill combo."""
    from keydaemon import _windows

    monkeypatch.setattr(_windows, "focused_window", lambda: "normal")
    monkeypatch.setattr(_windows, "listen_for_kill_combo", lambda on_kill: None)
