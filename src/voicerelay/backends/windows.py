"""Windows backend.

Windows only delivers keystrokes to the foreground window, so pressing an app's
mic shortcut means briefly bringing that app to the front:

1. Find the app's main window by process name (``EnumWindows`` + ``psutil``).
2. Bring it to the foreground. ``SetForegroundWindow`` is normally refused for
   background processes; attaching to the foreground thread's input queue is
   the documented way around that.
3. Optionally focus its chat box through UI Automation.
4. Press the keys with ``SendInput`` (via pynput).
5. Hand focus back to the window the user was in (or minimize the app).

The whole round trip usually takes 100 to 250 ms, and happens out of sight:
the window's minimize/restore animation is switched off, and if the app can't be
seen at all (minimized or fully covered), apps whose windows already use adjustable
opacity (Claude's do) are made fully transparent until they're put back. An app you can partly
see stays as it is, so it never vanishes and reappears.

For known apps, UI Automation also reports whether the app's mic button is on,
so the engine can follow dictation the user started or stopped in the app itself.
"""

from __future__ import annotations

import contextlib
import ctypes
import logging
import threading
import time
from collections.abc import Iterator
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any

import psutil
import win32api
import win32con
import win32gui
import win32process
from pynput import keyboard

from voicerelay.backends import ControlError, not_open_error
from voicerelay.config import MIC_BUTTON_PRESETS, MicButton, Platform

log = logging.getLogger(__name__)

# Private WinDLL instances: pynput sets argtypes on the shared ``ctypes.windll`` ones.
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")


def _declare(function: Any, restype: Any, *argtypes: Any) -> None:
    function.restype = restype
    function.argtypes = argtypes


_HWND, _DWORD, _BOOL, _BYTE = wintypes.HWND, wintypes.DWORD, wintypes.BOOL, ctypes.c_ubyte
_declare(user32.GetForegroundWindow, _HWND)
_declare(user32.ShowWindow, _BOOL, _HWND, ctypes.c_int)
_declare(user32.BringWindowToTop, _BOOL, _HWND)
_declare(user32.SetForegroundWindow, _BOOL, _HWND)
_declare(user32.GetWindowThreadProcessId, _DWORD, _HWND, ctypes.POINTER(_DWORD))
_declare(user32.AttachThreadInput, _BOOL, _DWORD, _DWORD, _BOOL)
_declare(user32.PeekMessageW, _BOOL, ctypes.POINTER(wintypes.MSG), _HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT)
_declare(user32.GetAsyncKeyState, ctypes.c_short, ctypes.c_int)
_declare(user32.keybd_event, None, _BYTE, _BYTE, _DWORD, ctypes.c_size_t)
_declare(
    user32.GetLayeredWindowAttributes,
    _BOOL,
    _HWND,
    ctypes.POINTER(_DWORD),
    ctypes.POINTER(_BYTE),
    ctypes.POINTER(_DWORD),
)
_declare(user32.SetLayeredWindowAttributes, _BOOL, _HWND, _DWORD, _BYTE, _DWORD)
_declare(kernel32.GetCurrentThreadId, _DWORD)
_declare(dwmapi.DwmGetWindowAttribute, ctypes.c_long, _HWND, _DWORD, ctypes.c_void_p, _DWORD)  # returns an HRESULT
_declare(dwmapi.DwmSetWindowAttribute, ctypes.c_long, _HWND, _DWORD, ctypes.c_void_p, _DWORD)

_DWMWA_TRANSITIONS_FORCEDISABLED = 3
_DWMWA_EXTENDED_FRAME_BOUNDS = 9
_DWMWA_CLOAKED = 14
_WS_EX_TRANSPARENT = 0x20
_EDGE_MARGIN = 8  # pixels at a window's edges that don't count as "can be seen"
_LWA_ALPHA = 0x2
# Empties the focused text box: select all, then delete. Ctrl+Z in the app brings the text back.
_CLEAR_COMBOS = [keyboard.HotKey.parse("<ctrl>+a"), keyboard.HotKey.parse("<delete>")]
_KEYEVENTF_EXTENDEDKEY = 0x0001
_KEYEVENTF_KEYUP = 0x0002
_VK_MENU = 0x12
_VK_LWIN, _VK_RWIN = 0x5B, 0x5C
# Left/right modifier keys, with the extended-key flag their key-up event needs.
_SIDED_MODIFIERS = (
    (0xA2, 0),  # left Ctrl
    (0xA3, _KEYEVENTF_EXTENDEDKEY),  # right Ctrl
    (0xA4, 0),  # left Alt
    (0xA5, _KEYEVENTF_EXTENDEDKEY),  # right Alt
    (0xA0, 0),  # left Shift
    (0xA1, 0),  # right Shift
)
_UIA_TREE_SCOPE_DESCENDANTS = 4
_UIA_TOGGLE_STATE_PROPERTY = 30086  # UIA_ToggleToggleStatePropertyId; 0 = off, 1 = on


# ---------------------------------------------------------------------- finding windows


def _strip_exe(name: str) -> str:
    name = name.strip().lower()
    return name.removesuffix(".exe")


def _is_cloaked(hwnd: int) -> bool:
    """True for windows that are 'visible' but hidden by DWM (e.g. suspended UWP apps)."""
    cloaked = ctypes.c_int(0)
    dwmapi.DwmGetWindowAttribute(hwnd, _DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    return cloaked.value != 0


def _top_level_windows() -> list[tuple[int, int, str]]:
    """App windows as ``(hwnd, pid, title)``, front to back.

    Only visible, titled, unowned windows: that excludes tooltips, dialogs owned by
    another window and the many invisible helper windows every app creates.
    """
    found: list[tuple[int, int, str]] = []

    def visit(hwnd: int, _: Any) -> bool:
        if win32gui.IsWindowVisible(hwnd) and not win32gui.GetWindow(hwnd, win32con.GW_OWNER):
            title = win32gui.GetWindowText(hwnd)
            if title and not _is_cloaked(hwnd):
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                found.append((hwnd, pid, title))
        return True

    win32gui.EnumWindows(visit, None)
    return found


def _process_name(pid: int, cache: dict[int, str]) -> str:
    if pid not in cache:
        try:
            cache[pid] = _strip_exe(psutil.Process(pid).name())
        except psutil.Error:
            cache[pid] = ""
    return cache[pid]


def _is_platform_window(hwnd: int, platform: Platform) -> bool:
    """Whether ``hwnd`` is a top-level window of the platform's app."""
    if not hwnd:
        return False
    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    want = _strip_exe(platform.process_name)
    title_part = platform.window_title.strip().lower()
    if want and _process_name(pid, {}) != want:
        return False
    return not title_part or title_part in win32gui.GetWindowText(hwnd).lower()


def find_window(platform: Platform) -> int | None:
    """The frontmost window belonging to the platform's app, or None if it isn't open."""
    want = _strip_exe(platform.process_name)
    title_part = platform.window_title.strip().lower()
    if not want and not title_part:
        raise ControlError(f"{platform.name}: choose the app in Settings.")
    names: dict[int, str] = {}
    for hwnd, pid, title in _top_level_windows():
        if want and _process_name(pid, names) != want:
            continue
        if title_part and title_part not in title.lower():
            continue
        return hwnd
    return None


# ---------------------------------------------------------------------- focusing windows


def _wait_until_foreground(hwnd: int, timeout: float = 0.5) -> bool:
    deadline = time.monotonic() + timeout
    while user32.GetForegroundWindow() != hwnd:
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.01)
    return True


def _set_animations(hwnd: int, on: bool) -> None:
    """Turn a window's minimize/restore animation on or off (DWM transitions)."""
    disabled = ctypes.c_int(0 if on else 1)
    dwmapi.DwmSetWindowAttribute(
        hwnd, _DWMWA_TRANSITIONS_FORCEDISABLED, ctypes.byref(disabled), ctypes.sizeof(disabled)
    )


def _frame(hwnd: int) -> tuple[int, int, int, int]:
    """The window's visible bounds, without the invisible resize borders Windows adds."""
    rect = wintypes.RECT()
    if dwmapi.DwmGetWindowAttribute(hwnd, _DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rect), ctypes.sizeof(rect)) == 0:
        return rect.left, rect.top, rect.right, rect.bottom
    return win32gui.GetWindowRect(hwnd)


def _covers(hwnd: int) -> bool:
    """Whether this window hides what's below it (shown, not minimized, not see-through)."""
    if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd) or _is_cloaked(hwnd):
        return False
    return not win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE) & _WS_EX_TRANSPARENT  # e.g. our own label


def _is_on_screen(hwnd: int) -> bool:
    """Whether any part of the window can be seen: it isn't minimized, off-screen, or
    entirely covered by the windows in front of it."""
    if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
        return False
    regions = []

    def region(rect: tuple[int, int, int, int]) -> Any:
        regions.append(win32gui.CreateRectRgnIndirect(rect))
        return regions[-1]

    try:
        # A sliver at the edges doesn't count: vanishing for a moment there goes unnoticed.
        left, top, right, bottom = _frame(hwnd)
        m = _EDGE_MARGIN
        seen = region((left + m, top + m, right - m, bottom - m))
        screens = region((0, 0, 0, 0))
        for _monitor, _dc, rect in win32api.EnumDisplayMonitors():
            win32gui.CombineRgn(screens, screens, region(rect), win32con.RGN_OR)
        if win32gui.CombineRgn(seen, seen, screens, win32con.RGN_AND) == win32con.NULLREGION:
            return False
        above = win32gui.GetWindow(hwnd, win32con.GW_HWNDPREV)
        while above:
            if (
                _covers(above)
                and win32gui.CombineRgn(seen, seen, region(_frame(above)), win32con.RGN_DIFF) == win32con.NULLREGION
            ):
                return False
            above = win32gui.GetWindow(above, win32con.GW_HWNDPREV)
        return True
    finally:
        for r in regions:
            win32gui.DeleteObject(r)


@contextlib.contextmanager
def _out_of_sight(hwnd: int, transparent: bool) -> Iterator[None]:
    """For a quick round trip: no animation, and if ``transparent``, the window fully
    transparent if it allows it.

    Only windows that already use layered-window opacity (Claude's do) are made
    transparent, and their opacity settings are put back afterwards, whatever happens.
    The animation is switched back on afterwards. Windows can't report whether an
    app had switched it off itself, but apps rarely do.
    """
    _set_animations(hwnd, False)
    key, alpha, flags = ctypes.c_ulong(), ctypes.c_ubyte(), ctypes.c_ulong()
    layered = bool(
        transparent
        and user32.GetLayeredWindowAttributes(hwnd, ctypes.byref(key), ctypes.byref(alpha), ctypes.byref(flags))
        and flags.value & _LWA_ALPHA
    )
    hidden = layered and bool(user32.SetLayeredWindowAttributes(hwnd, key, 0, flags))
    try:
        yield
    finally:
        if hidden:
            user32.SetLayeredWindowAttributes(hwnd, key, alpha, flags)
        _set_animations(hwnd, True)  # the user's own minimizing animates as usual


def _undo_interrupted_trip(hwnd: int) -> None:
    """Make the window visible again if a round trip never finished.

    ``_out_of_sight`` always puts a window back, unless AI Voice Relay itself is ended
    in that fraction of a second (e.g. from Task Manager). Then the app's window is
    left fully transparent. No app window is meant to be, so at the next start an
    opacity of zero is set back to full.
    """
    key, alpha, flags = ctypes.c_ulong(), ctypes.c_ubyte(), ctypes.c_ulong()
    if not user32.GetLayeredWindowAttributes(hwnd, ctypes.byref(key), ctypes.byref(alpha), ctypes.byref(flags)):
        return
    if flags.value & _LWA_ALPHA and alpha.value == 0:
        log.warning("Making a window visible again: a switch to it was cut short")
        user32.SetLayeredWindowAttributes(hwnd, key, 255, flags)
        _set_animations(hwnd, True)


def focus_window(hwnd: int) -> bool:
    """Bring a window to the foreground (restoring it if minimized). Returns success."""
    # AttachThreadInput requires this thread to have a message queue; peeking creates one.
    user32.PeekMessageW(ctypes.byref(wintypes.MSG()), None, 0, 0, 0)
    if win32gui.IsIconic(hwnd):
        user32.ShowWindow(hwnd, win32con.SW_RESTORE)

    foreground = user32.GetForegroundWindow()
    if foreground == hwnd:
        return True

    # Sharing the foreground thread's input state lets this thread take the foreground.
    this_thread = kernel32.GetCurrentThreadId()
    fg_thread = user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
    attached = bool(fg_thread and fg_thread != this_thread and user32.AttachThreadInput(fg_thread, this_thread, True))
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(fg_thread, this_thread, False)
    if _wait_until_foreground(hwnd):
        return True

    # Fallback: a synthetic Alt tap makes this process the "last input" owner,
    # which also satisfies SetForegroundWindow's rules.
    user32.keybd_event(_VK_MENU, 0, 0, 0)
    user32.keybd_event(_VK_MENU, 0, _KEYEVENTF_KEYUP, 0)
    user32.SetForegroundWindow(hwnd)
    return _wait_until_foreground(hwnd)


# ---------------------------------------------------------------------- keyboard


def _is_down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def release_held_modifiers() -> None:
    """Stop modifiers the user is still holding from merging with our keys.

    AI Voice Relay acts the moment the hotkey fires, usually while the user is still
    holding it. Pressing Ctrl+D while Ctrl+Alt+S is held would arrive as
    Ctrl+Alt+D, so held Ctrl/Alt/Shift get a synthetic key-up first. The Win key
    can't be released that way (a lone Win key-up opens the Start menu), so for
    it we wait until the user lets go.
    """
    deadline = time.monotonic() + 2.0
    while (_is_down(_VK_LWIN) or _is_down(_VK_RWIN)) and time.monotonic() < deadline:
        time.sleep(0.01)
    for vk, flags in _SIDED_MODIFIERS:
        if _is_down(vk):
            user32.keybd_event(vk, 0, flags | _KEYEVENTF_KEYUP, 0)


# ---------------------------------------------------------------------- UI Automation


class _Accessibility:
    """Finds controls in an app by their accessible name, using UI Automation.

    Used to focus the app's text box and to read whether its mic button is on.

    Uses the native ``FindFirst`` search, which takes about 40 ms in Claude;
    walking the tree from Python takes about 750 ms. Chromium/Electron apps only
    build their accessibility tree once a client asks for it, so the first
    search after the app starts can come back empty and is retried briefly.

    UI Automation is COM-based and must be initialised on each thread that uses it.
    """

    def __init__(self) -> None:
        self._local = threading.local()

    def _client(self) -> tuple[Any, Any]:
        if not hasattr(self._local, "client"):
            import uiautomation
            from uiautomation.uiautomation import _AutomationClient

            # Keep the initializer alive: COM stays initialised for this thread while it exists.
            self._local.com = uiautomation.UIAutomationInitializerInThread()
            self._local.client = _AutomationClient.instance().IUIAutomation
            self._local.module = uiautomation
        return self._local.client, self._local.module

    def _condition(self, control_type: str, names: tuple[str, ...]) -> Any:
        """Matches controls of this type whose name is one of ``names``."""
        client, uia = self._client()
        name_conditions = [client.CreatePropertyCondition(uia.PropertyId.NameProperty, n) for n in names]
        name_condition = name_conditions[0]
        for other in name_conditions[1:]:
            name_condition = client.CreateOrCondition(name_condition, other)
        return client.CreateAndCondition(
            client.CreatePropertyCondition(uia.PropertyId.ControlTypeProperty, getattr(uia.ControlType, control_type)),
            name_condition,
        )

    def _find(self, hwnd: int, control_type: str, names: tuple[str, ...], timeout: float) -> Any | None:
        """The first control of this type whose name is one of ``names``."""
        client, _uia = self._client()
        condition = self._condition(control_type, names)
        deadline = time.monotonic() + timeout
        while True:
            element = client.ElementFromHandle(hwnd).FindFirst(_UIA_TREE_SCOPE_DESCENDANTS, condition)
            if element:
                return element
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.05)

    def find_text_box(self, hwnd: int, name: str, timeout: float = 0.0) -> Any | None:
        return self._find(hwnd, "EditControl", (name,), timeout)

    def focus_text_box(self, hwnd: int, name: str, timeout: float = 1.0) -> bool:
        element = self.find_text_box(hwnd, name, timeout)
        if element is None:
            log.info("Text box %r not found", name)
            return False
        element.SetFocus()
        return True

    def mic_is_on(self, hwnd: int, button: MicButton) -> bool | None:
        """Whether the app is dictating, or None if that can't be told.

        Searched afresh every time: Claude swaps in a new "Stop dictation" button while
        dictating, and the old one, if remembered, keeps reading "off". All matches count,
        not just the first, as another pane may show its own idle mic button.
        """
        states = [
            True if name in button.stop else state for name, state in self._buttons(hwnd, button.stop + button.start)
        ]
        return True if True in states else False if False in states else None

    def _buttons(self, hwnd: int, names: tuple[str, ...]) -> list[tuple[str, bool | None]]:
        """The name and on/off state of every button with one of these names."""
        client, _uia = self._client()
        condition = self._condition("ButtonControl", names)
        found = client.ElementFromHandle(hwnd).FindAll(_UIA_TREE_SCOPE_DESCENDANTS, condition)
        elements = [found.GetElement(i) for i in range(found.Length)]
        return [(element.CurrentName, _toggle_state(element)) for element in elements]


def _toggle_state(element: Any) -> bool | None:
    try:
        value = element.GetCurrentPropertyValue(_UIA_TOGGLE_STATE_PROPERTY)
    except Exception:  # COMError: the element no longer exists
        return None
    return {0: False, 1: True}.get(value)  # anything else, such as 2: not an on/off button


# ---------------------------------------------------------------------- backend


@dataclass
class _Shown:
    hwnd: int  # the app's window
    previous: int  # the window that was in front before
    was_minimized: bool


class WindowsBackend:
    def __init__(self) -> None:
        self._keyboard = keyboard.Controller()
        self._ui = _Accessibility()

    def list_apps(self) -> list[tuple[str, str]]:
        names: dict[int, str] = {}
        return [(_process_name(pid, names), title) for _hwnd, pid, title in _top_level_windows()]

    def is_recording(self, platform: Platform) -> bool | None:
        button = MIC_BUTTON_PRESETS.get(_strip_exe(platform.process_name))
        if not button:
            return None
        hwnd = find_window(platform)
        return self._ui.mic_is_on(hwnd, button) if hwnd else None

    def warm(self, platform: Platform) -> None:
        """Get the app to build its accessibility tree now rather than on the first press."""
        hwnd = find_window(platform)
        if hwnd:
            _undo_interrupted_trip(hwnd)
        if hwnd and platform.input_name:
            found = self._ui.find_text_box(hwnd, platform.input_name, timeout=2.0) is not None
            log.info("%s: text box %r %s", platform.name, platform.input_name, "ready" if found else "not found")
            mic = {True: "on", False: "off"}.get(self.is_recording(platform), "unknown")
            log.info("%s: mic is %s", platform.name, mic)

    def test(self, platform: Platform) -> str:
        hwnd = find_window(platform)
        if hwnd is None:
            raise not_open_error(platform)
        if not focus_window(hwnd):
            raise ControlError(f"Windows wouldn't let AI Voice Relay switch to {platform.name}.")
        if not platform.input_name:
            return f"Found {platform.name} and brought it to the front."
        if self._ui.focus_text_box(hwnd, platform.input_name):
            return f"Found {platform.name} and focused its text box. The cursor should be blinking in it."
        return f"Found {platform.name}, but not its text box. The mic shortcut may still work."

    def show(self, platform: Platform) -> _Shown:
        hwnd = find_window(platform)
        if hwnd is None:
            raise not_open_error(platform)
        shown = _Shown(hwnd, user32.GetForegroundWindow(), bool(win32gui.IsIconic(hwnd)))
        if not focus_window(hwnd):
            raise ControlError(f"Windows wouldn't let AI Voice Relay switch to {platform.name}.")
        return shown

    def is_in_front(self, platform: Platform) -> bool:
        return _is_platform_window(user32.GetForegroundWindow(), platform)

    def hide(self, platform: Platform, shown: _Shown) -> None:
        if win32gui.IsWindow(shown.hwnd):
            self._restore(shown.hwnd, shown.previous, minimize=shown.was_minimized)

    def press(self, platform: Platform, keys: list[str], step_delay: float, clear: bool = False) -> dict[str, int]:
        timings: dict[str, int] = {}
        lap_start = time.perf_counter()

        def lap(step: str) -> None:
            nonlocal lap_start
            now = time.perf_counter()
            timings[step] = round((now - lap_start) * 1000)
            lap_start = now

        previous = user32.GetForegroundWindow()
        # Already in the app (any of its windows): press the keys there, and switch nothing.
        hwnd = previous if _is_platform_window(previous, platform) else find_window(platform)
        if hwnd is None:
            raise not_open_error(platform)
        combos = [keyboard.HotKey.parse(k) for k in keys if k]
        lap("find")

        was_minimized = bool(win32gui.IsIconic(hwnd))  # restored to take keys; put back after
        # A round trip (in and straight back out) happens out of sight: no animation, no flash.
        round_trip = previous != hwnd and platform.after != "stay"
        # If you can see part of the app, it stays visible: it can't vanish and reappear
        # (it does come forward for a moment). Minimized or fully covered, it goes see-through.
        out_of_sight = _out_of_sight(hwnd, transparent=not _is_on_screen(hwnd)) if round_trip else None
        with out_of_sight or contextlib.nullcontext():
            try:
                # Inside the try: even a failed switch may have restored a minimized app.
                if not focus_window(hwnd):
                    raise ControlError(f"Windows wouldn't let AI Voice Relay switch to {platform.name}.")
                lap("focus")
                in_text_box = False
                if platform.input_name:
                    try:
                        in_text_box = self._ui.focus_text_box(hwnd, platform.input_name)
                    except Exception:
                        log.exception("Could not focus the text box")  # the shortcut may work anyway
                    lap("textbox")
                if clear and in_text_box:
                    combos += _CLEAR_COMBOS
                elif clear:
                    log.info("%s: text box not found, so its text is left as it is", platform.name)
                time.sleep(step_delay)
                for i, combo in enumerate(combos):
                    if i:
                        time.sleep(step_delay)
                    release_held_modifiers()
                    self._tap(combo)
                lap("keys")
            finally:
                if round_trip:
                    time.sleep(step_delay)
                    self._restore(hwnd, previous, minimize=platform.after == "minimize" or was_minimized)
                lap("return")
        return timings

    def _tap(self, combo: list[Any]) -> None:
        *modifiers, key = combo
        for modifier in modifiers:
            self._keyboard.press(modifier)
        try:
            self._keyboard.tap(key)
        finally:
            for modifier in reversed(modifiers):
                self._keyboard.release(modifier)

    @staticmethod
    def _restore(hwnd: int, previous: int, minimize: bool) -> None:
        """Switch back to the previous window, minimizing the app first if asked."""
        if minimize:
            # SW_SHOWMINNOACTIVE doesn't activate another window; we choose which one next.
            user32.ShowWindow(hwnd, win32con.SW_SHOWMINNOACTIVE)
        if previous and previous != hwnd and win32gui.IsWindow(previous):
            focus_window(previous)
