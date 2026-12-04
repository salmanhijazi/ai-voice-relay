"""System-wide hotkeys, built on pynput listeners (on macOS, on our own event tap).

Hotkeys use pynput's format: ``"<ctrl>+<alt>+1"``, ``"<f9>"``, ``"<ctrl>+<shift>+v"``,
plus ``<mouse3>`` for middle click and ``<mouse4>``/``<mouse5>`` for the side buttons
(back and forward), alone or with modifiers: ``"<mouse5>"``, ``"<ctrl>+<mouse3>"``.
Left and right click and scrolling can't be hotkeys: you need them for everything else.
On Windows, volume and media keys can be hotkeys too, e.g. ``"<media_volume_mute>"``
(a volume knob's press).

Callbacks run on the operating system's input hooks. Windows silently removes
low-level hooks that respond too slowly, so callbacks must return quickly; the
engine only puts work on a queue from them. The mouse hook sees every mouse
movement, so it's only installed when a hotkey uses a mouse button.
"""

from __future__ import annotations

import ctypes
import functools
import logging
import sys
import time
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
WIN32_KEY_DOWN = frozenset({_WM_KEYDOWN, _WM_SYSKEYDOWN})  # hook messages for a key press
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


# Windows virtual-key code of a modifier -> the modifier (both sides, and the side-less codes).
_VK_MODIFIERS = {
    0x10: _Key.shift,
    0xA0: _Key.shift,
    0xA1: _Key.shift,
    0x11: _Key.ctrl,
    0xA2: _Key.ctrl,
    0xA3: _Key.ctrl,
    0x12: _Key.alt,
    0xA4: _Key.alt,
    0xA5: _Key.alt,
    0x5B: _Key.cmd,
    0x5C: _Key.cmd,
}
# Windows virtual-key code of each volume and media key -> its pynput name. Used as
# hotkeys they're hidden from other apps, so Volume Mute as a hotkey doesn't also mute.
MEDIA_KEYS: dict[int, str] = (
    {
        _Key[name].value.vk: name
        for name in (
            "media_volume_mute",
            "media_volume_down",
            "media_volume_up",
            "media_next",
            "media_previous",
            "media_play_pause",
        )
    }
    if sys.platform == "win32"
    else {}
)


# A held key repeats every few hundredths of a second, after a delay of at most a second.
_REPEAT_GAP = 1.5
_clock = time.monotonic
_VK_MENU_MASK = 0xE8  # a key code no key has

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32")  # private: pynput sets argtypes on the shared one
    _user32.keybd_event.argtypes = [ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_ulong, ctypes.c_size_t]
    _user32.keybd_event.restype = None


def _mask_menu_key() -> None:
    """Tap a key that does nothing, so that letting go of Alt or Win after a hidden press
    doesn't open the window's menu or the Start menu, as a lone Alt or Win press would."""
    _user32.keybd_event(_VK_MENU_MASK, 0, 0, 0)
    _user32.keybd_event(_VK_MENU_MASK, 0, 2, 0)  # KEYEVENTF_KEYUP


def _vk_token(vk: int) -> Any:
    """The normalized key for a Windows virtual-key code."""
    return _VK_MODIFIERS.get(vk) or ("vk", vk)


@functools.cache
def _vk_key_scan() -> Any:
    import ctypes

    # A private WinDLL instance: pynput sets argtypes on the shared ``ctypes.windll`` one.
    function = ctypes.WinDLL("user32").VkKeyScanW
    function.argtypes = [ctypes.c_wchar]
    function.restype = ctypes.c_short
    return function


def _vk_of_char(char: str) -> int | None:
    """Windows virtual-key code of the key that types ``char`` on the current layout."""
    code = _vk_key_scan()(char)
    return code & 0xFF if code != -1 else None


def _normalize(key: Any) -> Any:
    """Make keys comparable: left/right modifiers become one, other keys become key codes where possible."""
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
        if sys.platform == "win32":
            # The hook only knows key codes (with Ctrl held, "c" even arrives as "\x03").
            if vk is None and key.char:
                vk = _vk_of_char(key.char)
            if vk is not None:
                return _vk_token(vk)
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


@dataclass
class _Binding:
    keys: frozenset[Any]  # keyboard keys that must be down, the trigger included
    trigger: Any  # the key, or ("mouse", button), whose press fires the hotkey
    callback: Callable[[], None]
    when: Callable[[], bool] | None  # fires only while this returns True


class HotkeyManager:
    """Calls a function when a key combination is pressed anywhere on the system.

    A hotkey fires when its last key (or its mouse button) goes down while the
    others are held, once per press however long it is held. If several hotkeys
    match, only the most specific fires: Ctrl+Mouse 4 doesn't also fire Mouse 4's.
    That last key or button is hidden from other apps, with its auto-repeat and its
    release: the window in front never gets Ctrl+Alt+S (or "sss" while it's held),
    Mouse Button 5 doesn't also go forward in your browser, and Volume Mute doesn't
    also mute. The other keys, such as Ctrl and Alt, aren't hidden: they're already
    down by then. On Windows all of this happens in the hook itself: only there can
    an event be hidden, and only there is the order of events certain.
    """

    def __init__(self) -> None:
        self._bindings: list[_Binding] = []
        self._pressed: set[Any] = set()
        # trigger of a hotkey that fired -> when its press (or latest auto-repeat) came,
        # until its release
        self._held: dict[Any, float] = {}
        self._listener: keyboard.Listener | None = None
        self._mouse_listener: mouse.Listener | None = None
        self._tap: Any = None  # macOS only

    def add(
        self,
        combo: str,
        callback: Callable[[], None],
        *,
        when: Callable[[], bool] | None = None,
    ) -> bool:
        """Register a hotkey. ``when``, if given, is asked on each press whether to fire.

        Returns False (and logs why) if the combo is invalid.
        """
        try:
            keys = parse_hotkey(combo)
            key_part, button = split_mouse_button(combo)
            if button:
                trigger = ("mouse", button)
                keys -= {trigger}
            else:
                trigger = _normalize(keyboard.HotKey.parse(key_part)[-1])
        except ValueError as exc:
            log.error("Invalid hotkey %r: %s", combo, exc)
            return False
        self._bindings.append(_Binding(keys, trigger, callback, when))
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
        if any(isinstance(b.trigger, tuple) and b.trigger[0] == "mouse" for b in self._bindings):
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
        self._held.clear()

    def mouse_button_down(self, button: str) -> bool:
        """Fire the hotkeys using this mouse button and the held keys. Returns True to hide the press."""
        return self._down(("mouse", button))

    def mouse_button_up(self, button: str) -> bool:
        """Returns True if this button's press was hidden, so its release is hidden too."""
        return self._up(("mouse", button))

    def _win32_mouse_filter(self, msg: int, data: Any) -> bool:
        if msg not in _MOUSE_DOWN and msg not in _MOUSE_UP:
            return True  # moves, left/right clicks and scrolling pass straight through
        middle = msg in (_WM_MBUTTONDOWN, _WM_MBUTTONUP)
        button = "mouse3" if middle else _XBUTTON_TOKENS.get(data.mouseData >> 16)
        if button is None or self._mouse_listener is None:
            return True
        fires = msg in _MOUSE_DOWN and ("mouse", button) not in self._held
        hide = self.mouse_button_down(button) if msg in _MOUSE_DOWN else self.mouse_button_up(button)
        if hide:
            if fires:
                self._mask_menu()
            self._mouse_listener.suppress_event()  # raises: the app under the cursor never sees it
        return False  # handled; the listener has no callbacks to call

    def _on_click(self, _x: int, _y: int, button: Any, pressed: bool, *_: Any) -> None:
        token = mouse_token(button)
        if token:
            self.mouse_button_down(token) if pressed else self.mouse_button_up(token)

    def on_mac_event(self, kind: str, code: Any, pressed: bool, modifiers: set[str]) -> bool:
        """Handle an event from the macOS event tap. Returns True to hide it from other apps."""
        # Every event says which modifiers are held, so there's no need to track them.
        held = {key for key in self._pressed if isinstance(key, tuple)}
        self._pressed = held | {keyboard.Key[name] for name in modifiers}
        if kind == "mouse":
            return self.mouse_button_down(code) if pressed else self.mouse_button_up(code)
        if kind == "key":
            return self._key_down(("vk", code)) if pressed else self._key_up(("vk", code))
        return False

    def _win32_filter(self, msg: int, data: Any) -> bool:
        key = _vk_token(data.vkCode)
        fires = msg in WIN32_KEY_DOWN and key not in self._held
        if msg in WIN32_KEY_DOWN:
            hide = self._key_down(key)
        elif msg in (_WM_KEYUP, _WM_SYSKEYUP):
            hide = self._key_up(key)
        else:
            return False
        if hide and self._listener is not None:
            if fires:
                self._mask_menu()
            self._listener.suppress_event()  # raises: no app ever sees this key event
        return False  # handled; pynput needn't report it again

    def _mask_menu(self) -> None:
        """After hiding a hotkey's press: see ``_mask_menu_key``."""
        if _Key.alt in self._pressed or _Key.cmd in self._pressed:
            _mask_menu_key()

    def _on_press(self, key: Any, *_: Any) -> None:
        if key is not None:
            self._key_down(_normalize(key))

    def _on_release(self, key: Any, *_: Any) -> None:
        if key is not None:
            self._key_up(_normalize(key))

    def _key_down(self, key: Any) -> bool:
        """Returns True to hide the key press from other apps."""
        self._pressed.add(key)
        return self._down(key)

    def _key_up(self, key: Any) -> bool:
        """Returns True to hide the key release from other apps."""
        self._pressed.discard(key)
        return self._up(key)

    def _down(self, trigger: Any) -> bool:
        """Fire the hotkeys this key or button completes. Returns True if one fired, to hide it."""
        now = _clock()
        held_since = self._held.get(trigger)
        if held_since is not None:
            # Timed, as nothing else tells a repeat apart from a new press after a missed
            # release (e.g. while the lock screen was up): a hidden press never counts as
            # down in Windows, and AI Voice Relay's own Ctrl/Alt key-ups (see the backend)
            # make the hotkey's other keys look released while they're still held.
            if now - held_since < _REPEAT_GAP:
                self._held[trigger] = now
                return True  # auto-repeat of a held hotkey
            del self._held[trigger]
        matches = [
            b
            for b in self._bindings
            if b.trigger == trigger and b.keys <= self._pressed and (b.when is None or b.when())
        ]
        if not matches:
            return False
        most_keys = max(len(b.keys) for b in matches)
        self._held[trigger] = now
        for binding in matches:
            if len(binding.keys) == most_keys:
                try:
                    binding.callback()
                except Exception:
                    log.exception("Hotkey callback failed")
        return True

    def _up(self, trigger: Any) -> bool:
        """Returns True if the trigger's press was hidden, so its release is hidden too."""
        return self._held.pop(trigger, None) is not None
