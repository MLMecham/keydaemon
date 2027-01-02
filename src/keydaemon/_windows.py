"""Working around Windows: admin windows and display scaling. Everything here does
nothing on other systems.

Admin windows: while a program running as administrator is focused, Windows hides key presses from a
normal keydaemon and throws away the input it sends, without reporting an error. So:

- The emergency kill combo is also registered with Windows itself (RegisterHotKey),
  which does hear it there.
- A key let go of there may still be down, so it is let go of again afterwards.
- A key the user let go of there still looks held to pynput, so hotkey listeners
  check with Windows before trusting what they remember.

Display scaling: see real_pixels().
"""
from __future__ import annotations

import struct
import sys
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import lru_cache
from typing import Any


_POLL = 0.1            # seconds between looks at which window is focused
_KILL_RETRY_MS = 1000  # how often to retry claiming the kill combo from another process
_KILL_SPREAD = 0.5     # how long the kill signal stays up for other processes to see

# GLOBAL_KILL_KEY the way RegisterHotKey wants it.
_KILL_MODIFIERS = 0x0001 | 0x0002 | 0x0004 | 0x4000  # alt, ctrl, shift, no auto-repeat
_KILL_VK = 0x7B  # F12

_MOUSE_VKS = {"left": 0x01, "right": 0x02, "middle": 0x04}


@lru_cache(maxsize=None)
def _api() -> Any:
    """The Windows functions used here, with their types declared, or None elsewhere."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import POINTER, c_int, c_short, c_ubyte, c_void_p, c_wchar, c_wchar_p
    from ctypes.wintypes import BOOL, DWORD, HANDLE, HBITMAP, HDC, HWND, MSG, UINT
    from types import SimpleNamespace

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

    def declare(dll: Any, name: str, result: Any, *args: Any) -> Any:
        function = getattr(dll, name)
        function.restype, function.argtypes = result, args
        return function

    set_dpi = getattr(user32, "SetThreadDpiAwarenessContext", None)  # Windows 10 and later
    if set_dpi is not None:
        set_dpi.restype, set_dpi.argtypes = c_void_p, (c_void_p,)

    return SimpleNamespace(
        SetThreadDpiAwarenessContext=set_dpi,
        GetDC=declare(user32, "GetDC", HDC, HWND),
        ReleaseDC=declare(user32, "ReleaseDC", c_int, HWND, HDC),
        GetPixel=declare(gdi32, "GetPixel", DWORD, HDC, c_int, c_int),
        CreateCompatibleDC=declare(gdi32, "CreateCompatibleDC", HDC, HDC),
        CreateDIBSection=declare(
            gdi32, "CreateDIBSection", HBITMAP,
            HDC, c_void_p, UINT, POINTER(c_void_p), HANDLE, DWORD,
        ),
        SelectObject=declare(gdi32, "SelectObject", HANDLE, HDC, HANDLE),
        BitBlt=declare(
            gdi32, "BitBlt", BOOL, HDC, c_int, c_int, c_int, c_int, HDC, c_int, c_int, DWORD
        ),
        GdiFlush=declare(gdi32, "GdiFlush", BOOL),
        DeleteObject=declare(gdi32, "DeleteObject", BOOL, HANDLE),
        DeleteDC=declare(gdi32, "DeleteDC", BOOL, HDC),
        ctypes=ctypes,
        GetForegroundWindow=declare(user32, "GetForegroundWindow", HWND),
        GetWindowThreadProcessId=declare(
            user32, "GetWindowThreadProcessId", DWORD, HWND, POINTER(DWORD)
        ),
        GetAsyncKeyState=declare(user32, "GetAsyncKeyState", c_short, c_int),
        GetSystemMetrics=declare(user32, "GetSystemMetrics", c_int, c_int),
        VkKeyScanW=declare(user32, "VkKeyScanW", c_short, c_wchar),
        RegisterHotKey=declare(user32, "RegisterHotKey", BOOL, HWND, c_int, UINT, UINT),
        PeekMessageW=declare(user32, "PeekMessageW", BOOL, POINTER(MSG), HWND, UINT, UINT, UINT),
        MsgWaitForMultipleObjects=declare(
            user32, "MsgWaitForMultipleObjects", DWORD, DWORD, POINTER(HANDLE), BOOL, DWORD, DWORD
        ),
        GetCurrentProcessId=declare(kernel32, "GetCurrentProcessId", DWORD),
        OpenProcess=declare(kernel32, "OpenProcess", HANDLE, DWORD, BOOL, DWORD),
        CloseHandle=declare(kernel32, "CloseHandle", BOOL, HANDLE),
        CreateEventW=declare(kernel32, "CreateEventW", HANDLE, c_void_p, BOOL, BOOL, c_wchar_p),
        SetEvent=declare(kernel32, "SetEvent", BOOL, HANDLE),
        ResetEvent=declare(kernel32, "ResetEvent", BOOL, HANDLE),
        OpenProcessToken=declare(
            advapi32, "OpenProcessToken", BOOL, HANDLE, DWORD, POINTER(HANDLE)
        ),
        GetTokenInformation=declare(
            advapi32, "GetTokenInformation", BOOL, HANDLE, c_int, c_void_p, DWORD, POINTER(DWORD)
        ),
        GetSidSubAuthorityCount=declare(
            advapi32, "GetSidSubAuthorityCount", POINTER(c_ubyte), c_void_p
        ),
        GetSidSubAuthority=declare(
            advapi32, "GetSidSubAuthority", POINTER(DWORD), c_void_p, DWORD
        ),
    )


# ---------------------------------------------------------------------------
# Display scaling
# ---------------------------------------------------------------------------

_PER_MONITOR_AWARE_V2 = -4


@contextmanager
def real_pixels() -> Iterator[None]:
    """Make mouse and screen positions in this block mean real screen pixels.

    With display scaling on, Windows otherwise gives a program mouse positions in
    scaled-down units while screenshots stay in real pixels, so the two disagree. Set
    for this thread only, because a program using keydaemon may have its own windows,
    and changing the whole process would resize them.
    """
    api = _api()
    if api is None or api.SetThreadDpiAwarenessContext is None:
        yield
        return
    before = api.SetThreadDpiAwarenessContext(_PER_MONITOR_AWARE_V2)
    try:
        yield
    finally:
        if before:
            api.SetThreadDpiAwarenessContext(before)


def read_pixel(x: int, y: int) -> tuple[int, int, int] | None:
    """The color of one pixel on any monitor, or None if it can't be read this way.

    Much faster than a screenshot, which Pillow always takes of the whole screen.
    """
    api = _api()
    if api is None:
        return None
    with real_pixels():
        screen = api.GetDC(None)
        if not screen:
            return None
        try:
            color = api.GetPixel(screen, x, y)
        finally:
            api.ReleaseDC(None, screen)
    if color == 0xFFFFFFFF:  # CLR_INVALID: not on any monitor
        return None
    return color & 0xFF, color >> 8 & 0xFF, color >> 16 & 0xFF


_SRCCOPY = 0x00CC0020


def read_region(x: int, y: int, width: int, height: int) -> bytes | None:
    """The pixels of a rectangle, or None if it can't be read this way.

    Four bytes each (blue, green, red, unused), left to right, then top to bottom.
    Parts that are on no monitor are black. Copies only the rectangle, where Pillow
    copies every monitor and then cuts it out.
    """
    api = _api()
    if api is None:
        return None
    # BITMAPINFOHEADER: 32 bits a pixel, and a negative height puts the top row first.
    header = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = api.ctypes.c_void_p()
    with real_pixels():
        screen = api.GetDC(None)
        if not screen:
            return None
        memory = bitmap = None
        try:
            memory = api.CreateCompatibleDC(screen)
            bitmap = api.CreateDIBSection(screen, header, 0, api.ctypes.byref(bits), None, 0)
            if not memory or not bitmap:
                return None
            before = api.SelectObject(memory, bitmap)
            copied = api.BitBlt(memory, 0, 0, width, height, screen, x, y, _SRCCOPY)
            api.GdiFlush()  # the copy may still be queued
            data = api.ctypes.string_at(bits, width * height * 4) if copied else None
            api.SelectObject(memory, before)
            return data
        finally:
            if bitmap:
                api.DeleteObject(bitmap)
            if memory:
                api.DeleteDC(memory)
            api.ReleaseDC(None, screen)


def screen_bounds() -> tuple[int, int, int, int] | None:
    """(x, y, width, height) around every monitor in real pixels, or None if not on Windows."""
    if sys.platform != "win32":
        return None
    with real_pixels():
        return tuple(_api().GetSystemMetrics(what) for what in (76, 77, 78, 79))  # SM_*VIRTUALSCREEN


# ---------------------------------------------------------------------------
# Which kind of window is focused
# ---------------------------------------------------------------------------

_ACCESS_DENIED = 5
_PROTECTED = sys.maxsize  # Windows won't even say, which it only does for programs above us


def _integrity_level(api: Any, pid: int) -> int | None:
    """How privileged a process is (higher is more), or None if that can't be read.

    Windows blocks input by comparing these levels. "Is it elevated?" is not the same
    question: some programs sit above a normal one without being elevated.
    """
    ctypes = api.ctypes
    from ctypes.wintypes import DWORD, HANDLE

    def failure() -> int | None:
        return _PROTECTED if ctypes.get_last_error() == _ACCESS_DENIED else None

    process = api.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return failure()
    try:
        token = HANDLE()
        if not api.OpenProcessToken(process, 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
            return failure()
        try:
            info, size = ctypes.create_string_buffer(256), DWORD()
            if not api.GetTokenInformation(token, 25, info, 256, ctypes.byref(size)):
                return None  # 25: TokenIntegrityLevel
            sid = ctypes.cast(info, ctypes.POINTER(ctypes.c_void_p))[0]
            last = api.GetSidSubAuthorityCount(sid)[0] - 1
            return api.GetSidSubAuthority(sid, last)[0]
        finally:
            api.CloseHandle(token)
    finally:
        api.CloseHandle(process)


@lru_cache(maxsize=None)
def _own_level() -> int | None:
    api = _api()
    return _integrity_level(api, api.GetCurrentProcessId())


def focused_window() -> str:
    """"admin" if the focused window is out of our reach, "none" if nothing is focused
    (a lock screen, or a switch between windows), otherwise "normal"."""
    api = _api()
    if api is None:
        return "normal"
    from ctypes.wintypes import DWORD

    window = api.GetForegroundWindow()
    if not window:
        return "none"
    pid = DWORD()
    api.GetWindowThreadProcessId(window, api.ctypes.byref(pid))
    level, own = _integrity_level(api, pid.value), _own_level()
    return "admin" if level is not None and own is not None and level > own else "normal"


# ---------------------------------------------------------------------------
# Letting go of keys
# ---------------------------------------------------------------------------

# Releases that Windows may have thrown away: (name, is it a mouse button). The name
# alone isn't enough, because "left" is both a button and an arrow key.
_unsure: set[tuple[str, bool]] = set()
_unsure_lock = threading.Lock()
_repeater: threading.Thread | None = None


def let_go(release: Callable[[], None], name: str, mouse: bool = False) -> None:
    """Run `release`. If an admin window may have blocked it, do it again once a normal
    window is focused."""
    global _repeater
    blocked = focused_window() == "admin"
    release()
    if not blocked and focused_window() != "admin":
        return
    with _unsure_lock:
        _unsure.add((name, mouse))
        if _repeater is None:
            # Not a daemon thread: Python waits for it before exiting, so a program
            # that ends while an admin window is focused can't leave a key down.
            _repeater = threading.Thread(target=_repeat_releases, name="kd-release")
            _repeater.start()


def unsure_releases() -> bool:
    """Whether any key or button is still waiting to be let go of again."""
    with _unsure_lock:
        return bool(_unsure)


def _repeat_releases() -> None:
    global _repeater
    while True:
        time.sleep(_POLL)
        if focused_window() != "normal":
            continue
        with _unsure_lock:
            waiting = list(_unsure)
        for name, mouse in waiting:
            try:
                _release_if_stuck(name, mouse)
            except Exception:
                traceback.print_exc()
        if focused_window() != "normal":
            continue  # these may have been blocked as well
        with _unsure_lock:
            _unsure.difference_update(waiting)
            if not _unsure:
                _repeater = None
                return


def _release_if_stuck(name: str, mouse: bool) -> None:
    from keydaemon.actions import _held_keys, _held_lock, _held_mouse_buttons, _resolve_key

    with _held_lock:
        if name in (_held_mouse_buttons if mouse else _held_keys):
            return  # a running macro is holding it again, and will let go itself
    if mouse:
        from pynput.mouse import Button, Controller

        if _is_down(_MOUSE_VKS.get(name)):
            Controller().release(getattr(Button, name))
        return
    from pynput.keyboard import Controller as Keyboard
    from pynput.keyboard import Key

    key = _resolve_key(name, Key)
    if _is_down(_char_vk(name) if isinstance(key, str) else key.value.vk):
        Keyboard().release(key)


def _char_vk(char: str) -> int | None:
    scan = _api().VkKeyScanW(char) if len(char) == 1 else -1
    return None if scan == -1 else scan & 0xFF


def _is_down(vk: int | None) -> bool:
    """Whether Windows says a key is down. True if that can't be told."""
    api = _api()
    if api is None or vk is None:
        return True
    if vk in _MOUSE_VKS.values() and api.GetSystemMetrics(23):
        return True  # swapped mouse buttons: left and right are reported the other way round
    return bool(api.GetAsyncKeyState(vk) & 0x8000)


# ---------------------------------------------------------------------------
# Hotkey listeners
# ---------------------------------------------------------------------------

def hotkey_listener(hotkeys: dict[str, Callable[[], None]]) -> Any:
    """pynput's GlobalHotKeys, minus keys it only thinks are held.

    It remembers a key as held until it hears the release, which it never does if the
    key was let go of in an admin window. F12 alone could then fire the kill combo, and
    the next press of an F8 hotkey would be ignored.
    """
    from pynput import keyboard

    if _api() is None:
        return keyboard.GlobalHotKeys(hotkeys)

    def before_event(msg: int, data: object) -> bool:
        # Runs before Windows counts the key as down, so this also catches a new press
        # of a key whose last release was missed, and leaves auto-repeats alone.
        if msg in (0x0100, 0x0104):  # WM_KEYDOWN, WM_SYSKEYDOWN
            _forget_released_keys(listener)
        return True

    listener = keyboard.GlobalHotKeys(hotkeys, win32_event_filter=before_event)
    return listener


def _forget_released_keys(listener: Any) -> None:
    # pynput has no public way to do this. If its internals change, this does nothing.
    for hotkey in getattr(listener, "_hotkeys", ()):
        state = getattr(hotkey, "_state", None)
        for key in list(state or ()):
            code = getattr(key, "value", key)
            vk = code.vk if code.vk is not None else _char_vk(code.char or "")
            if not _is_down(vk):
                state.discard(key)


# ---------------------------------------------------------------------------
# The emergency kill combo
# ---------------------------------------------------------------------------

_kill_thread: threading.Thread | None = None
_kill_thread_lock = threading.Lock()


def listen_for_kill_combo(on_kill: Callable[[], None]) -> None:
    """Call `on_kill` when the combo is pressed, even while an admin window is focused.

    An addition to the pynput listener, not a replacement. Starts once per process.
    Only one process can claim a combo, so whichever has it signals the others.
    """
    global _kill_thread
    if _api() is None:
        return
    with _kill_thread_lock:
        if _kill_thread is None:
            _kill_thread = threading.Thread(
                target=_kill_loop, args=(on_kill,), daemon=True, name="kd-kill-combo"
            )
            _kill_thread.start()


def _kill_loop(on_kill: Callable[[], None], event_name: str = "Local\\keydaemon-kill") -> None:
    from ctypes.wintypes import HANDLE, MSG

    api = _api()
    # Stays up until reset, and disappears with the last process using it. None if a
    # keydaemon running as admin owns it: then each can only hear the combo itself.
    event = api.CreateEventW(None, True, False, event_name)
    handles = (HANDLE * 1)(event)
    message = MSG()
    claimed = False
    while True:
        if not claimed:
            claimed = bool(api.RegisterHotKey(None, 1, _KILL_MODIFIERS, _KILL_VK))
        # Sleeps until the combo is pressed or another process signals.
        woke = api.MsgWaitForMultipleObjects(
            1 if event else 0, handles, False, _KILL_RETRY_MS, 0x0088  # QS_HOTKEY, QS_POSTMESSAGE
        )
        pressed = False
        while api.PeekMessageW(api.ctypes.byref(message), None, 0, 0, 1):
            pressed = pressed or message.message == 0x0312  # WM_HOTKEY
        if not pressed and not (event and woke == 0):
            continue
        if pressed and event:
            api.SetEvent(event)
        try:
            on_kill()
        except Exception:
            traceback.print_exc()
        if event:
            time.sleep(_KILL_SPREAD)
            api.ResetEvent(event)
