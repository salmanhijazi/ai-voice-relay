"""A Tk widget that records a key combination: click it, press the keys, done."""

from __future__ import annotations

import re
import sys
import tkinter as tk
from tkinter import ttk

# Tk keysym of a modifier -> pynput modifier name.
_MODIFIERS = {
    "Control_L": "ctrl",
    "Control_R": "ctrl",
    "Alt_L": "alt",
    "Alt_R": "alt",
    "Shift_L": "shift",
    "Shift_R": "shift",
    "Win_L": "cmd",
    "Win_R": "cmd",
    "Super_L": "cmd",
    "Super_R": "cmd",
    "Meta_L": "cmd",
    "Meta_R": "cmd",
}
_MODIFIER_ORDER = ["ctrl", "alt", "shift", "cmd"]
_MODIFIER_LABELS = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "cmd": "Win" if sys.platform == "win32" else "Cmd"}

# Tk keysym -> pynput special key name.
_SPECIAL_KEYS = {
    "space": "space",
    "Return": "enter",
    "Tab": "tab",
    "Insert": "insert",
    "Home": "home",
    "End": "end",
    "Prior": "page_up",
    "Next": "page_down",
    "Up": "up",
    "Down": "down",
    "Left": "left",
    "Right": "right",
    "Pause": "pause",
    "Scroll_Lock": "scroll_lock",
    "Caps_Lock": "caps_lock",
}
_PUNCTUATION = {
    "comma": ",",
    "period": ".",
    "slash": "/",
    "semicolon": ";",
    "apostrophe": "'",
    "bracketleft": "[",
    "bracketright": "]",
    "backslash": "\\",
    "minus": "-",
    "equal": "=",
    "grave": "`",
}
# Windows virtual-key codes of punctuation keys (US layout), so Shift doesn't change them.
_VK_PUNCTUATION = {
    0xBA: ";",
    0xBB: "=",
    0xBC: ",",
    0xBD: "-",
    0xBE: ".",
    0xBF: "/",
    0xC0: "`",
    0xDB: "[",
    0xDC: "\\",
    0xDD: "]",
    0xDE: "'",
}
_FUNCTION_KEY = re.compile(r"f\d{1,2}")

_PROMPT = "Press the keys... (Esc to cancel)"
_NEED_MODIFIER = "Add Ctrl, Alt, Shift or Win... (Esc to cancel)"


def key_token(keysym: str, keycode: int) -> str | None:
    """The pynput token for a non-modifier key (``"d"``, ``"1"``, ``"<f9>"``), or None if unsupported.

    On Windows ``keycode`` is the virtual-key code, which ignores Shift: Shift+1
    records as ``"1"`` rather than ``"!"``.
    """
    if sys.platform == "win32":
        if 0x30 <= keycode <= 0x39 or 0x41 <= keycode <= 0x5A:  # digits and letters
            return chr(keycode).lower()
        if 0x70 <= keycode <= 0x87:  # F1 to F24
            return f"<f{keycode - 0x6F}>"
        if keycode in _VK_PUNCTUATION:
            return _VK_PUNCTUATION[keycode]
    if keysym in _SPECIAL_KEYS:
        return f"<{_SPECIAL_KEYS[keysym]}>"
    if keysym in _PUNCTUATION:
        return _PUNCTUATION[keysym]
    if _FUNCTION_KEY.fullmatch(keysym.lower()):
        return f"<{keysym.lower()}>"
    if len(keysym) == 1 and keysym.isprintable():
        return keysym.lower()
    return None


def format_hotkey(combo: str) -> str:
    """Human-readable form of a pynput combo: ``"<ctrl>+<alt>+1"`` -> ``"Ctrl + Alt + 1"``."""
    parts = []
    for token in combo.split("+") if combo else []:
        name = token.strip().strip("<>")
        if name in _MODIFIER_LABELS:
            parts.append(_MODIFIER_LABELS[name])
        elif _FUNCTION_KEY.fullmatch(name):
            parts.append(name.upper())
        elif token.startswith("<"):
            parts.append(name.replace("_", " ").title())
        else:
            parts.append(name.upper())
    return " + ".join(parts)


class HotkeyField(ttk.Frame):
    """Click the field, press a key combination, and it's set. Esc cancels; Backspace clears.

    ``variable`` holds the combo in pynput format, e.g. ``"<ctrl>+<alt>+1"``.
    With ``require_modifier`` (the default), bare keys such as ``A`` are rejected,
    since they'd fire while typing; function keys are always allowed.
    """

    def __init__(self, parent: tk.Misc, variable: tk.StringVar, require_modifier: bool = True, width: int = 26) -> None:
        super().__init__(parent)
        self.variable = variable
        self.require_modifier = require_modifier
        self._display = tk.StringVar()
        self._held: set[str] = set()
        self._recording = False

        self.entry = ttk.Entry(self, textvariable=self._display, width=width, state="readonly", cursor="hand2")
        self.entry.pack(side="left", fill="x", expand=True)
        ttk.Button(self, text="Clear", width=6, command=self.clear).pack(side="left", padx=(4, 0))

        self.entry.bind("<Button-1>", self._start)
        self.entry.bind("<KeyPress>", self._on_press)
        self.entry.bind("<KeyRelease>", self._on_release)
        self.entry.bind("<FocusOut>", lambda _event: self._stop())
        variable.trace_add("write", lambda *_: self._show_value())
        self._show_value()

    def clear(self) -> None:
        self.variable.set("")
        self._stop()

    def _show_value(self) -> None:
        if not self._recording:
            self._display.set(format_hotkey(self.variable.get()) or "Click to set")

    def _show_held(self) -> None:
        held = [_MODIFIER_LABELS[m] for m in _MODIFIER_ORDER if m in self._held]
        self._display.set(" + ".join(held) + " + ..." if held else _PROMPT)

    def _start(self, _event: tk.Event | None = None) -> str:
        self._recording = True
        self._held.clear()
        self._display.set(_PROMPT)
        self.entry.focus_set()
        return "break"  # stop Tk's default handling (text selection, menu keys)

    def _stop(self) -> None:
        self._recording = False
        self._held.clear()
        self._show_value()

    def _on_press(self, event: tk.Event) -> str:
        if not self._recording:
            if event.keysym in ("Return", "space"):  # keyboard users can start recording too
                return self._start()
            return "break"

        modifier = _MODIFIERS.get(event.keysym)
        if modifier:
            self._held.add(modifier)
            self._show_held()
            return "break"
        if not self._held and event.keysym == "Escape":
            self._stop()
            return "break"
        if not self._held and event.keysym in ("BackSpace", "Delete"):
            self.clear()
            return "break"

        token = key_token(event.keysym, event.keycode)
        if token is None:
            return "break"
        modifiers = [m for m in _MODIFIER_ORDER if m in self._held]
        if self.require_modifier and not modifiers and not _FUNCTION_KEY.fullmatch(token.strip("<>")):
            self._display.set(_NEED_MODIFIER)
            return "break"
        self._recording = False
        self._held.clear()
        self.variable.set("+".join([f"<{m}>" for m in modifiers] + [token]))
        return "break"

    def _on_release(self, event: tk.Event) -> str:
        modifier = _MODIFIERS.get(event.keysym)
        if modifier and self._recording:
            self._held.discard(modifier)
            self._show_held()
        return "break"
