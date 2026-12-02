"""Watches key and mouse-button presses system-wide, through a Quartz event tap.

Used instead of pynput's listeners. Those look up the keyboard layout on a background
thread, which recent macOS versions can stop an app for, and they can't tell the extra
mouse buttons apart.

Needs the Accessibility permission. Without it the tap can't be created, so this keeps
trying: hotkeys start working once the user grants it, without a restart.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

import Quartz

from voicerelay.macos.keys import MOUSE_TOKENS, modifiers_from_flags

log = logging.getLogger(__name__)

# Marks events AI Voice Relay posts itself, so they can never trigger its own hotkeys.
OWN_EVENT = 0x41565245

# (kind, code, pressed, modifiers) -> True to hide the event from every other app.
# kind is "key" (code: key code), "mouse" (code: token) or "modifiers" (code: None).
EventCallback = Callable[[str, Any, bool, set[str]], bool]

_KEY_EVENTS = (Quartz.kCGEventKeyDown, Quartz.kCGEventKeyUp)
_MOUSE_EVENTS = (Quartz.kCGEventOtherMouseDown, Quartz.kCGEventOtherMouseUp)
_DISABLED_EVENTS = (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput)
_RETRY_SECONDS = 2.0


class EventTap:
    """``on_event`` runs on the tap's own thread and must return quickly."""

    def __init__(self, on_event: EventCallback) -> None:
        self._on_event = on_event
        self._stopping = threading.Event()
        self._tap: Any = None

    def start(self) -> None:
        threading.Thread(target=self._run, name="event-tap", daemon=True).start()

    def stop(self) -> None:
        self._stopping.set()
        if self._tap is not None:
            Quartz.CGEventTapEnable(self._tap, False)

    def _create(self) -> Any:
        mask = Quartz.CGEventMaskBit(Quartz.kCGEventFlagsChanged)
        for event_type in (*_KEY_EVENTS, *_MOUSE_EVENTS):
            mask |= Quartz.CGEventMaskBit(event_type)
        return Quartz.CGEventTapCreate(
            Quartz.kCGSessionEventTap,
            Quartz.kCGHeadInsertEventTap,
            Quartz.kCGEventTapOptionDefault,
            mask,
            self._callback,
            None,
        )

    def _run(self) -> None:
        warned = False
        while (tap := self._create()) is None:
            if not warned:
                log.warning("Hotkeys are off until AI Voice Relay gets the Accessibility permission")
                warned = True
            if self._stopping.wait(_RETRY_SECONDS):
                return
        self._tap = tap
        source = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
        Quartz.CFRunLoopAddSource(Quartz.CFRunLoopGetCurrent(), source, Quartz.kCFRunLoopDefaultMode)
        Quartz.CGEventTapEnable(tap, True)
        while not self._stopping.is_set():
            Quartz.CFRunLoopRunInMode(Quartz.kCFRunLoopDefaultMode, 0.5, False)
        Quartz.CFMachPortInvalidate(tap)

    def _callback(self, _proxy: Any, event_type: int, event: Any, _refcon: Any) -> Any:
        """Return the event to let it through, or None to hide it."""
        if event_type in _DISABLED_EVENTS:  # macOS turns slow taps off; turn it back on
            if not self._stopping.is_set():
                Quartz.CGEventTapEnable(self._tap, True)
            return event
        try:
            return None if self._handle(event_type, event) else event
        except Exception:
            log.exception("Hotkey handling failed")
            return event

    def _handle(self, event_type: int, event: Any) -> bool:
        if self._stopping.is_set():
            return False
        if Quartz.CGEventGetIntegerValueField(event, Quartz.kCGEventSourceUserData) == OWN_EVENT:
            return False
        modifiers = modifiers_from_flags(Quartz.CGEventGetFlags(event))
        if event_type in _KEY_EVENTS:
            code = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
            return self._on_event("key", code, event_type == Quartz.kCGEventKeyDown, modifiers)
        if event_type in _MOUSE_EVENTS:
            number = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGMouseEventButtonNumber)
            token = MOUSE_TOKENS.get(number)
            pressed = event_type == Quartz.kCGEventOtherMouseDown
            return self._on_event("mouse", token, pressed, modifiers) if token else False
        self._on_event("modifiers", None, False, modifiers)
        return False  # never hide Ctrl, Option, Shift or Command
