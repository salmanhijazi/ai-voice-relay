"""System-wide hotkeys, built on pynput listeners (on macOS, on our own event tap).

Hotkeys use pynput's format: ``"<ctrl>+<alt>+1"``, ``"<f9>"``, ``"<ctrl>+<shift>+v"``,
plus ``<mouse3>`` for middle click and ``<mouse4>``/``<mouse5>`` for the side buttons
(back and forward), alone or with modifiers: ``"<mouse5>"``, ``"<ctrl>+<mouse3>"``.
Left and right click and scrolling can't be hotkeys: you need them for everything else.

Callbacks run on the operating system's input hooks. Windows silently removes
low-level hooks that respond too slowly, so callbacks must return quickly; the
engine only puts work on a queue from them. The mouse hook sees every mouse
movement, so it's only installed when a hotkey uses a mouse button.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pynput import keyboard, mouse

from voicerelay.macos.keys import KEY_CODES

log = logging.getLogger(__name__)

_Key = keyboard.Key
_MODIFIER_ALIASES = {
    _Key.ctrl_l: _Key.ctrl,
    _Key.ctrl_r: _Key.ctrl,
    _Key.alt_l: _Key.alt,
    _Key.alt_r: _Key.alt,
    _Key.alt_gr: _Key.alt,
    _Key.shift_l: _Key.shift,
    _Key.shift_r: _Key.shift,
    _Key.cmd_l: _Key.cmd,
    _Key.cmd_r: _Key.cmd,
}
_MODIFIERS = {_Key.ctrl, _Key.alt, _Key.shift, _Key.cmd}
_WM_KEYDOWN, _WM_KEYUP, _WM_SYSKEYDOWN, _WM_SYSKEYUP = 0x100, 0x101, 0x104, 0x105
_WM_MBUTTONDOWN, _WM_MBUTTONUP = 0x207, 0x208
_WM_XBUTTONDOWN, _WM_XBUTTONUP = 0x20B, 0x20C
_MOUSE_DOWN = (_WM_MBUTTONDOWN, _WM_XBUTTONDOWN)
_MOUSE_UP = (_WM_MBUTTONUP, _WM_XBUTTONUP)

# pynput's name for a mouse button -> hotkey token. Windows calls the side buttons XBUTTON1
# and XBUTTON2; mouse software such as Razer Synapse calls them Mouse Button 4 and 5.
# Looked up by name because pynput only defines the side buttons on some systems.
_BUTTON_TOKENS = {"middle": "mouse3", "x1": "mouse4", "x2": "mouse5", "button8": "mouse4", "button9": "mouse5"}
MOUSE_TOKENS = frozenset(_BUTTON_TOKENS.values())
_XBUTTON_TOKENS = {1: "mouse4", 2: "mouse5"}  # high word of the hook's mouseData -> token


def _normalize(key: Any) -> Any:
    """Make keys comparable: left/right modifiers become one, letters ignore Ctrl and Shift."""
    if isinstance(key, keyboard.Key):
        key = _MODIFIER_ALIASES.get(key, key)
        if key in _MODIFIERS:
            return key
        # pynput reports a pressed F9 as Key.f9, but parses "<f9>" into its key code.
        return ("vk", key.value.vk)
    if isinstance(key, keyboard.KeyCode):
        vk = key.vk
        if sys.platform == "darwin":
            # Option changes the character (Option+1 types "¡"), so compare key codes only.
            return ("vk", KEY_CODES.get((key.char or "").lower()) if vk is None else vk)
        # Windows reports Ctrl+C as the control character "\x03". Letters and digits
        # have virtual-key codes equal to their ASCII codes, so use those instead.
        if sys.platform == "win32" and vk is not None and (0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A):
            return ("char", chr(vk).lower())
        if key.char:
            return ("char", key.char.lower())
        return ("vk", vk)
    return key


def mouse_token(button: Any) -> str | None:
    """Hotkey token of a pynput mouse button, or None if it can't be a hotkey."""
    return _BUTTON_TOKENS.get(button.name)


def split_mouse_button(combo: str) -> tuple[str, str | None]:
    """Split a hotkey into its keyboard part and its mouse button token (or None).

    ``"<ctrl>+<mouse5>"`` -> ``("<ctrl>", "mouse5")``. Raises ValueError for more than one button.
    """
    parts = [part.strip() for part in combo.split("+")] if combo else []
    buttons = [part.strip("<>").lower() for part in parts if part.strip("<>").lower() in MOUSE_TOKENS]
    if len(buttons) > 1:
        raise ValueError("a hotkey can use only one mouse button")
    keys = "+".join(part for part in parts if part.strip("<>").lower() not in MOUSE_TOKENS)
    return keys, (buttons[0] if buttons else None)


def parse_hotkey(combo: str) -> frozenset[Any]:
    """The set of normalized keys (and mouse button) in a hotkey. Raises ValueError if invalid."""
    keys, button = split_mouse_button(combo)
    parsed = frozenset(_normalize(k) for k in keyboard.HotKey.parse(keys)) if keys else frozenset()
    if button:
        return parsed | {("mouse", button)}
    if not parsed:
        raise ValueError("empty hotkey")
    return parsed


def _trigger_vk(combo: str) -> int | None:
    """Windows virtual-key code of the hotkey's last (non-modifier) key."""
    if sys.platform != "win32" or split_mouse_button(combo)[1]:
        return None
    key = keyboard.HotKey.parse(combo)[-1]
    if isinstance(key, keyboard.Key):
        return key.value.vk
    if key.vk is not None:
        return key.vk
    if key.char:
        import ctypes

        # A private WinDLL instance: pynput sets argtypes on the shared ``ctypes.windll`` one.
        vk_key_scan = ctypes.WinDLL("user32").VkKeyScanW
        vk_key_scan.argtypes = [ctypes.c_wchar]
        vk_key_scan.restype = ctypes.c_short
        code = vk_key_scan(key.char)
        return code & 0xFF if code != -1 else None
    return None


@dataclass
class _Binding:
    keys: frozenset[Any]  # keyboard keys only
    callback: Callable[[], None]
    trigger_vk: int | None
    mouse_button: str | None = None  # "mouse4" / "mouse5" for mouse hotkeys


class HotkeyManager:
    """Calls a function when a key combination is pressed anywhere on the system.

    Each hotkey fires once per press, however long it is held. On Windows, the
    auto-repeat of a held hotkey is swallowed, so holding Ctrl+Alt+S never types
    "sss" into whatever window is in front. Likewise a mouse button used as a
    hotkey is swallowed, so Mouse Button 5 doesn't also go forward in your browser.
    """

    def __init__(self) -> None:
        self._bindings: list[_Binding] = []
        self._pressed: set[Any] = set()
        self._active: set[int] = set()  # indexes of bindings currently held down
        self._swallow_repeats: set[int] = set()  # trigger keys whose auto-repeat to drop
        self._swallow_mouse_up: set[str] = set()  # buttons whose press was swallowed
        self._listener: keyboard.Listener | None = None
        self._mouse_listener: mouse.Listener | None = None
        self._tap: Any = None  # macOS only

    def add(self, combo: str, callback: Callable[[], None]) -> bool:
        """Register a hotkey. Returns False (and logs why) if the combo is invalid."""
        try:
            keys = parse_hotkey(combo)
            trigger_vk = _trigger_vk(combo)
            button = split_mouse_button(combo)[1]
        except ValueError as exc:
            log.error("Invalid hotkey %r: %s", combo, exc)
            return False
        self._bindings.append(_Binding(keys - {("mouse", button)}, callback, trigger_vk, button))
        return True

    def start(self) -> None:
        if self._listener is not None or self._tap is not None or not self._bindings:
            return
        if sys.platform == "darwin":
            from voicerelay.macos.event_tap import EventTap

            self._tap = EventTap(self.on_mac_event)
            self._tap.start()
            return
        win32 = sys.platform == "win32"
        options = {"win32_event_filter": self._win32_filter} if win32 else {}
        self._listener = keyboard.Listener(on_press=self._on_press, on_release=self._on_release, **options)
        self._listener.daemon = True
        self._listener.start()
        if any(b.mouse_button for b in self._bindings):
            # On Windows the filter does all the work, as only it can swallow the click.
            mouse_options = {"win32_event_filter": self._win32_mouse_filter} if win32 else {"on_click": self._on_click}
            self._mouse_listener = mouse.Listener(**mouse_options)
            self._mouse_listener.daemon = True
            self._mouse_listener.start()

    def stop(self) -> None:
        for listener in (self._listener, self._mouse_listener, self._tap):
            if listener is not None:
                listener.stop()
        self._listener = self._mouse_listener = self._tap = None
        self._pressed.clear()
        self._active.clear()
        self._swallow_repeats.clear()
        self._swallow_mouse_up.clear()

    def mouse_button_down(self, button: str) -> bool:
        """Fire the hotkeys using this mouse button and the held keys. Returns True if any fired."""
        fired = False
        for binding in self._bindings:
            if binding.mouse_button == button and binding.keys <= self._pressed:
                fired = True
                try:
                    binding.callback()
                except Exception:
                    log.exception("Hotkey callback failed")
        return fired

    def _win32_mouse_filter(self, msg: int, data: Any) -> bool:
        if msg not in _MOUSE_DOWN and msg not in _MOUSE_UP:
            return True  # moves, left/right clicks and scrolling pass straight through
        middle = msg in (_WM_MBUTTONDOWN, _WM_MBUTTONUP)
        button = "mouse3" if middle else _XBUTTON_TOKENS.get(data.mouseData >> 16)
        if button is None or self._mouse_listener is None:
            return True
        if msg in _MOUSE_DOWN:
            if self.mouse_button_down(button):
                self._swallow_mouse_up.add(button)
                self._mouse_listener.suppress_event()  # the app under the cursor never sees it
        elif button in self._swallow_mouse_up:
            self._swallow_mouse_up.discard(button)
            self._mouse_listener.suppress_event()
        return True

    def _on_click(self, _x: int, _y: int, button: Any, pressed: bool, *_: Any) -> None:
        token = mouse_token(button)
        if token and pressed:
            self.mouse_button_down(token)

    def on_mac_event(self, kind: str, code: Any, pressed: bool, modifiers: set[str]) -> bool:
        """Handle an event from the macOS event tap. Returns True to hide it from other apps."""
        # Every event says which modifiers are held, so there's no need to track them.
        held = {key for key in self._pressed if isinstance(key, tuple)}
        self._pressed = held | {keyboard.Key[name] for name in modifiers}
        self._forget_released()
        if kind == "mouse":
            if pressed:
                if not self.mouse_button_down(code):
                    return False
                self._swallow_mouse_up.add(code)
                return True
            swallow = code in self._swallow_mouse_up
            self._swallow_mouse_up.discard(code)
            return swallow
        if kind == "key":
            if not pressed:
                self._key_up(("vk", code))
                swallow = code in self._swallow_repeats
                self._swallow_repeats.discard(code)
                return swallow
            if code in self._swallow_repeats:
                return True  # auto-repeat of a held hotkey
            if self._key_down(("vk", code)):
                self._swallow_repeats.add(code)
                return True
        return False

    def _win32_filter(self, msg: int, data: Any) -> bool:
        vk = data.vkCode
        if vk in self._swallow_repeats:
            if msg in (_WM_KEYUP, _WM_SYSKEYUP):
                self._swallow_repeats.discard(vk)
            elif msg in (_WM_KEYDOWN, _WM_SYSKEYDOWN) and self._listener is not None:
                self._listener.suppress_event()  # this repeat never reaches any app
        return True

    def _on_press(self, key: Any, *_: Any) -> None:
        if key is not None:
            self._key_down(_normalize(key))

    def _on_release(self, key: Any, *_: Any) -> None:
        if key is not None:
            self._key_up(_normalize(key))

    def _key_down(self, key: Any) -> bool:
        """Returns True if a hotkey fired."""
        fired = False
        self._pressed.add(key)
        for index, binding in enumerate(self._bindings):
            if binding.mouse_button:
                continue  # fired by mouse_button_down
            if index not in self._active and binding.keys <= self._pressed:
                fired = True
                self._active.add(index)
                if binding.trigger_vk is not None:
                    self._swallow_repeats.add(binding.trigger_vk)
                try:
                    binding.callback()
                except Exception:
                    log.exception("Hotkey callback failed")
        return fired

    def _key_up(self, key: Any) -> None:
        self._pressed.discard(key)
        self._forget_released()

    def _forget_released(self) -> None:
        self._active = {i for i in self._active if self._bindings[i].keys <= self._pressed}
