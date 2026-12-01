"""System-wide hotkeys, built on a pynput keyboard listener.

Hotkeys use pynput's format: ``"<ctrl>+<alt>+1"``, ``"<f9>"``, ``"<ctrl>+<shift>+v"``.

Callbacks run on the operating system's keyboard hook. Windows silently removes
low-level hooks that respond too slowly, so callbacks must return quickly; the
engine only puts work on a queue from them.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pynput import keyboard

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
_WM_KEYDOWN, _WM_KEYUP, _WM_SYSKEYDOWN, _WM_SYSKEYUP = 0x100, 0x101, 0x104, 0x105


def _normalize(key: Any) -> Any:
    """Make keys comparable: left/right modifiers become one, letters ignore Ctrl and Shift."""
    if isinstance(key, keyboard.Key):
        return _MODIFIER_ALIASES.get(key, key)
    if isinstance(key, keyboard.KeyCode):
        vk = key.vk
        # Windows reports Ctrl+C as the control character "\x03". Letters and digits
        # have virtual-key codes equal to their ASCII codes, so use those instead.
        if sys.platform == "win32" and vk is not None and (0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A):
            return ("char", chr(vk).lower())
        if key.char:
            return ("char", key.char.lower())
        return ("vk", vk)
    return key


def parse_hotkey(combo: str) -> frozenset[Any]:
    """The set of normalized keys in a hotkey. Raises ValueError if the combo is invalid."""
    return frozenset(_normalize(k) for k in keyboard.HotKey.parse(combo))


def _trigger_vk(combo: str) -> int | None:
    """Windows virtual-key code of the hotkey's last (non-modifier) key."""
    if sys.platform != "win32":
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
    keys: frozenset[Any]
    callback: Callable[[], None]
    trigger_vk: int | None


class HotkeyManager:
    """Calls a function when a key combination is pressed anywhere on the system.

    Each hotkey fires once per press, however long it is held. On Windows, the
    auto-repeat of a held hotkey is swallowed, so holding Ctrl+Alt+S never types
    "sss" into whatever window is in front.
    """

    def __init__(self) -> None:
        self._bindings: list[_Binding] = []
        self._pressed: set[Any] = set()
        self._active: set[int] = set()  # indexes of bindings currently held down
        self._swallow_repeats: set[int] = set()  # trigger keys whose auto-repeat to drop
        self._listener: keyboard.Listener | None = None

    def add(self, combo: str, callback: Callable[[], None]) -> bool:
        """Register a hotkey. Returns False (and logs why) if the combo is invalid."""
        try:
            keys = parse_hotkey(combo)
            trigger_vk = _trigger_vk(combo)
        except ValueError as exc:
            log.error("Invalid hotkey %r: %s", combo, exc)
            return False
        self._bindings.append(_Binding(keys, callback, trigger_vk))
        return True

    def start(self) -> None:
        if self._listener is not None or not self._bindings:
            return
        options = {"win32_event_filter": self._win32_filter} if sys.platform == "win32" else {}
        self._listener = keyboard.Listener(on_press=self._on_press, on_release=self._on_release, **options)
        self._listener.daemon = True
        self._listener.start()

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None
        self._pressed.clear()
        self._active.clear()
        self._swallow_repeats.clear()

    def _win32_filter(self, msg: int, data: Any) -> bool:
        vk = data.vkCode
        if vk in self._swallow_repeats:
            if msg in (_WM_KEYUP, _WM_SYSKEYUP):
                self._swallow_repeats.discard(vk)
            elif msg in (_WM_KEYDOWN, _WM_SYSKEYDOWN) and self._listener is not None:
                self._listener.suppress_event()  # this repeat never reaches any app
        return True

    def _on_press(self, key: Any) -> None:
        self._pressed.add(_normalize(key))
        for index, binding in enumerate(self._bindings):
            if index not in self._active and binding.keys <= self._pressed:
                self._active.add(index)
                if binding.trigger_vk is not None:
                    self._swallow_repeats.add(binding.trigger_vk)
                try:
                    binding.callback()
                except Exception:
                    log.exception("Hotkey callback failed")

    def _on_release(self, key: Any) -> None:
        self._pressed.discard(_normalize(key))
        self._active = {i for i in self._active if self._bindings[i].keys <= self._pressed}
