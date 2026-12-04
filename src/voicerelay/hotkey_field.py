"""A Tk widget that records a key combination: click it, press the keys, done.

It can also record middle click and the mouse's side buttons (Mouse Button 4
and 5), and on Windows the volume and media keys (e.g. a volume knob). Tk
doesn't report those, so while recording, short-lived pynput listeners watch
for them and hand them to Tk through a queue.
"""

from __future__ import annotations

import queue
import re
import sys
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Any

from voicerelay.hotkeys import MEDIA_KEYS, WIN32_KEY_DOWN
from voicerelay.macos.keys import KEY_NAMES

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
_MODIFIER_LABELS = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "cmd": "Win"}
if sys.platform == "darwin":
    _MODIFIER_LABELS |= {"alt": "Option", "cmd": "Cmd"}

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
_PROMPT_MOUSE = "Press keys or a mouse button..."
_NEED_MODIFIER = f"Add Ctrl, {_MODIFIER_LABELS['alt']}, Shift or {_MODIFIER_LABELS['cmd']}... (Esc to cancel)"
_MOUSE_LABELS = {"mouse3": "Middle Click", "mouse4": "Mouse Button 4", "mouse5": "Mouse Button 5"}
_KEY_LABELS = _MOUSE_LABELS | {
    "media_volume_mute": "Volume Mute",
    "media_volume_down": "Volume Down",
    "media_volume_up": "Volume Up",
    "media_next": "Next Track",
    "media_previous": "Previous Track",
    "media_play_pause": "Play/Pause",
}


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
    if sys.platform == "darwin":
        # Tk on macOS keeps the key code in the top 8 bits. Option changes the keysym
        # (Option+1 is "exclamdown"), so the key code is the one to trust.
        name = KEY_NAMES.get((keycode >> 24) & 0xFF)
        if name:
            return name if len(name) == 1 else f"<{name}>"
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
        elif name in _KEY_LABELS:
            parts.append(_KEY_LABELS[name])
        elif _FUNCTION_KEY.fullmatch(name):
            parts.append(name.upper())
        elif token.startswith("<"):
            parts.append(name.replace("_", " ").title())
        else:
            parts.append(name.upper())
    return " + ".join(parts)


def _mouse_button_listener(on_token: Callable[[str], None]) -> Any:
    """A listener, not yet started, that reports presses of mouse buttons that can be hotkeys."""
    if sys.platform == "darwin":
        from voicerelay.macos.event_tap import EventTap

        def on_event(kind: str, code: Any, pressed: bool, _modifiers: set[str]) -> bool:
            if kind == "mouse" and pressed:
                on_token(code)
            return False

        return EventTap(on_event)

    from pynput import mouse

    from voicerelay.hotkeys import mouse_token

    def on_click(_x: int, _y: int, button: Any, pressed: bool, *_: Any) -> None:
        token = mouse_token(button)
        if pressed and token:
            on_token(token)

    return mouse.Listener(on_click=on_click)  # a daemon thread


def _media_key_listener(on_token: Callable[[str], None]) -> Any:
    """A listener, not yet started, that reports volume and media keys and keeps them from acting.

    Windows only: elsewhere these keys can't be hotkeys yet.
    """
    from pynput import keyboard

    listener: keyboard.Listener

    def event_filter(msg: int, data: Any) -> bool:
        name = MEDIA_KEYS.get(data.vkCode)
        if name:
            if msg in WIN32_KEY_DOWN:
                on_token(name)
            listener.suppress_event()  # don't change the volume while recording
        return False

    listener = keyboard.Listener(win32_event_filter=event_filter)  # a daemon thread
    return listener


class HotkeyField(ttk.Frame):
    """Click the field, press a key combination, and it's set. Esc cancels; Backspace clears.

    ``variable`` holds the combo in pynput format, e.g. ``"<ctrl>+<alt>+1"``.
    With ``require_modifier`` (the default), bare keys such as ``A`` are rejected,
    since they'd fire while typing; function keys are always allowed.
    With ``allow_mouse``, middle click, Mouse Button 4 and 5 and (on Windows) the volume
    and media keys can be recorded too, alone or with modifiers. Leave it off for
    shortcuts AI Voice Relay types into an app.
    """

    def __init__(
        self,
        parent: tk.Misc,
        variable: tk.StringVar,
        require_modifier: bool = True,
        allow_mouse: bool = False,
        width: int = 26,
    ) -> None:
        super().__init__(parent)
        self.variable = variable
        self.require_modifier = require_modifier
        self.allow_mouse = allow_mouse
        self._display = tk.StringVar()
        self._held: set[str] = set()
        self._recording = False
        self._listeners: list[Any] = []  # watch mouse buttons and media keys while recording, which Tk misses
        self._extra_inputs: queue.SimpleQueue[str] = queue.SimpleQueue()

        self.entry = ttk.Entry(self, textvariable=self._display, width=width, state="readonly", cursor="hand2")
        self.entry.pack(side="left", fill="x", expand=True)
        ttk.Button(self, text="Clear", width=6, command=self.clear).pack(side="left", padx=(4, 0))

        self.entry.bind("<Button-1>", self._start)
        self.entry.bind("<KeyPress>", self._on_press)
        self.entry.bind("<KeyRelease>", self._on_release)
        self.entry.bind("<FocusOut>", lambda _event: self._stop())
        self.entry.bind("<Destroy>", lambda _event: self._stop_watching_extras())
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
        self._display.set(" + ".join(held) + " + ..." if held else self._prompt())

    def _prompt(self) -> str:
        return _PROMPT_MOUSE if self.allow_mouse else _PROMPT

    def _start(self, _event: tk.Event | None = None) -> str:
        self._recording = True
        self._held.clear()
        self._display.set(self._prompt())
        self.entry.focus_set()
        if self.allow_mouse:
            self._watch_extras()
        return "break"  # stop Tk's default handling (text selection, menu keys)

    def _stop(self) -> None:
        self._recording = False
        self._held.clear()
        self._stop_watching_extras()
        self._show_value()

    def _set(self, combo: str) -> None:
        self._recording = False
        self._held.clear()
        self._stop_watching_extras()
        self.variable.set(combo)

    # Mouse buttons and media keys: pynput reports them on its own threads; Tk polls the queue.

    def _watch_extras(self) -> None:
        if self._listeners:
            return
        self._listeners = [_mouse_button_listener(self._extra_inputs.put)]
        if sys.platform == "win32":
            self._listeners.append(_media_key_listener(self._extra_inputs.put))
        for listener in self._listeners:
            listener.start()
        self._poll_extras()

    def _poll_extras(self) -> None:
        if not self._recording or not self._listeners:
            return
        try:
            token = self._extra_inputs.get_nowait()
        except queue.Empty:
            self.after(30, self._poll_extras)
            return
        modifiers = [m for m in _MODIFIER_ORDER if m in self._held]
        self._set("+".join([f"<{m}>" for m in modifiers] + [f"<{token}>"]))

    def _stop_watching_extras(self) -> None:
        for listener in self._listeners:
            listener.stop()
        self._listeners = []
        while not self._extra_inputs.empty():
            self._extra_inputs.get_nowait()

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
        self._set("+".join([f"<{m}>" for m in modifiers] + [token]))
        return "break"

    def _on_release(self, event: tk.Event) -> str:
        modifier = _MODIFIERS.get(event.keysym)
        if modifier and self._recording:
            self._held.discard(modifier)
            self._show_held()
        return "break"
