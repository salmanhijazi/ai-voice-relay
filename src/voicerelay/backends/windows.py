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

The whole round trip usually takes 100 to 250 ms.

For known apps, UI Automation also reports whether the app's mic button is on,
so the engine can follow dictation the user started or stopped in the app itself.
"""

from __future__ import annotations

import ctypes
import logging
import threading
import time
from ctypes import wintypes
from typing import Any

import psutil
import win32con
import win32gui
import win32process
from pynput import keyboard

from voicerelay.backends import ControlError, not_open_error
from voicerelay.config import MIC_BUTTON_PRESETS, Platform

log = logging.getLogger(__name__)

# Private WinDLL instances: pynput sets argtypes on the shared ``ctypes.windll`` ones.
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

_DWMWA_CLOAKED = 14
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
    try:
        dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), _DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    except OSError:
        return False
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
            self._local.mic = None  # (hwnd, element) of the last mic button found
        return self._local.client, self._local.module

    def _find(self, hwnd: int, control_type: str, names: tuple[str, ...], timeout: float) -> Any | None:
        """The first control of this type whose name is one of ``names``."""
        client, uia = self._client()
        name_conditions = [client.CreatePropertyCondition(uia.PropertyId.NameProperty, n) for n in names]
        name_condition = name_conditions[0]
        for other in name_conditions[1:]:
            name_condition = client.CreateOrCondition(name_condition, other)
        condition = client.CreateAndCondition(
            client.CreatePropertyCondition(uia.PropertyId.ControlTypeProperty, getattr(uia.ControlType, control_type)),
            name_condition,
        )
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

    def mic_is_on(self, hwnd: int, names: tuple[str, ...]) -> bool | None:
        """Whether the mic button is switched on, or None if it can't be found.

        The button is remembered, so after the first search each check is a single
        property read (a few ms). If the app replaced the button, search again.
        """
        self._client()
        cached = self._local.mic
        if cached and cached[0] == hwnd:
            state = _toggle_state(cached[1])
            if state is not None:
                return state
        element = self._find(hwnd, "ButtonControl", names, timeout=0.0)
        self._local.mic = (hwnd, element) if element else None
        return _toggle_state(element) if element else None


def _toggle_state(element: Any) -> bool | None:
    try:
        value = element.GetCurrentPropertyValue(_UIA_TOGGLE_STATE_PROPERTY)
    except Exception:  # COMError: the element no longer exists
        return None
    return value == 1 if isinstance(value, int) else None  # anything else: not a toggle button


# ---------------------------------------------------------------------- backend


class WindowsBackend:
    def __init__(self) -> None:
        self._keyboard = keyboard.Controller()
        self._ui = _Accessibility()

    def list_apps(self) -> list[tuple[str, str]]:
        names: dict[int, str] = {}
        return [(_process_name(pid, names), title) for _hwnd, pid, title in _top_level_windows()]

    def is_recording(self, platform: Platform) -> bool | None:
        names = MIC_BUTTON_PRESETS.get(_strip_exe(platform.process_name))
        if not names:
            return None
        hwnd = find_window(platform)
        return self._ui.mic_is_on(hwnd, names) if hwnd else None

    def warm(self, platform: Platform) -> None:
        """Get the app to build its accessibility tree now rather than on the first press."""
        if not platform.input_name:
            return
        hwnd = find_window(platform)
        if hwnd:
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

    def press(self, platform: Platform, keys: list[str], step_delay: float) -> dict[str, int]:
        timings: dict[str, int] = {}
        lap_start = time.perf_counter()

        def lap(step: str) -> None:
            nonlocal lap_start
            now = time.perf_counter()
            timings[step] = round((now - lap_start) * 1000)
            lap_start = now

        hwnd = find_window(platform)
        if hwnd is None:
            raise not_open_error(platform)
        combos = [keyboard.HotKey.parse(k) for k in keys if k]
        lap("find")

        previous = user32.GetForegroundWindow()
        was_minimized = bool(win32gui.IsIconic(hwnd))  # restored to take keys; put back after
        if not focus_window(hwnd):
            raise ControlError(f"Windows wouldn't let AI Voice Relay switch to {platform.name}.")
        lap("focus")
        try:
            if platform.input_name:
                try:
                    self._ui.focus_text_box(hwnd, platform.input_name)
                except Exception:
                    log.exception("Could not focus the text box")  # the shortcut may work anyway
                lap("textbox")
            time.sleep(step_delay)
            for i, combo in enumerate(combos):
                if i:
                    time.sleep(step_delay)
                release_held_modifiers()
                self._tap(combo)
            lap("keys")
        finally:
            time.sleep(step_delay)
            self._restore(platform, hwnd, previous, was_minimized)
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

    def _restore(self, platform: Platform, hwnd: int, previous: int, was_minimized: bool) -> None:
        """Apply ``platform.after``. An app that was minimized is always minimized again."""
        if platform.after == "stay":
            return
        if platform.after == "minimize" or was_minimized:
            # SW_SHOWMINNOACTIVE doesn't activate another window; we choose which one next.
            user32.ShowWindow(hwnd, win32con.SW_SHOWMINNOACTIVE)
        if previous and previous != hwnd and win32gui.IsWindow(previous):
            focus_window(previous)
