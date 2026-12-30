"""macOS backend. A skeleton: written, but never tried by a person on a real Mac.

Same steps as the Windows backend, with macOS's own tools:

1. Find the app by name among the running apps (``NSWorkspace``).
2. Bring it to the front through the Accessibility API, since newer macOS versions
   can refuse a plain "activate" from a background app.
3. Optionally focus its text box, found by its accessible name.
4. Press the keys as Quartz events. Each carries its own modifiers, so keys the user
   is still holding don't mix in.
5. Go back to the previous app, or minimize.

To check on a Mac (see CONTRIBUTING.md): Claude's mic shortcut there, the names of its
text box and mic button, and how the mic button reports on and off.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from collections.abc import Callable
from typing import Any

import AppKit
import ApplicationServices as AX  # noqa: N814
import Quartz

from voicerelay.backends import ControlError, not_open_error
from voicerelay.config import MIC_BUTTON_PRESETS, Platform
from voicerelay.macos.event_tap import OWN_EVENT
from voicerelay.macos.keys import parse_combo
from voicerelay.macos.system import has_accessibility

log = logging.getLogger(__name__)

_TEXT_ROLES = {"AXTextArea", "AXTextField"}
_BUTTON_ROLES = {"AXButton", "AXCheckBox"}
_MAX_ELEMENTS = 5000  # give up searching an app after this many controls
_MIC_SEARCH_SECONDS = 0.2  # the mic check runs every second or two, so it must be quick
# Empties the focused text box: select all, then delete. Cmd+Z in the app brings the text back.
_CLEAR_COMBOS = ("<cmd>+a", "<backspace>")


# ---------------------------------------------------------------------- Accessibility API


def _get(element: Any, attribute: str) -> Any | None:
    error, value = AX.AXUIElementCopyAttributeValue(element, attribute, None)
    return value if error == 0 else None


def _set(element: Any, attribute: str, value: Any) -> bool:
    return AX.AXUIElementSetAttributeValue(element, attribute, value) == 0


def _find(root: Any, roles: set[str], names: tuple[str, ...], time_limit: float = 2.0) -> Any | None:
    """The first control with one of these roles and names, searching level by level."""
    queue = deque([root])
    deadline = time.monotonic() + time_limit
    for _ in range(_MAX_ELEMENTS):
        if not queue or time.monotonic() > deadline:
            return None
        element = queue.popleft()
        if _get(element, "AXRole") in roles and any(_get(element, a) in names for a in ("AXDescription", "AXTitle")):
            return element
        queue.extend(_get(element, "AXChildren") or ())
    return None


# ---------------------------------------------------------------------- apps and keys


def _running_apps() -> list[Any]:
    """Apps with a Dock icon, leaving out background helpers."""
    apps = AppKit.NSWorkspace.sharedWorkspace().runningApplications()
    return [a for a in apps if a.activationPolicy() == AppKit.NSApplicationActivationPolicyRegular]


def _find_app(platform: Platform) -> Any | None:
    want = platform.process_name.strip().lower()
    if not want:
        raise ControlError(f"{platform.name}: choose the app in Settings.")
    return next((app for app in _running_apps() if (app.localizedName() or "").lower() == want), None)


def _ax_app(app: Any) -> Any:
    element = AX.AXUIElementCreateApplication(app.processIdentifier())
    # Electron apps such as Claude only describe their controls once asked to.
    _set(element, "AXManualAccessibility", True)
    return element


def _bring_to_front(ax_app: Any, timeout: float = 0.5) -> bool:
    _set(ax_app, "AXFrontmost", True)
    deadline = time.monotonic() + timeout
    while not _get(ax_app, "AXFrontmost"):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.01)
    return True


def _tap(combo: str) -> None:
    flags, code = parse_combo(combo)
    for pressed in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(None, code, pressed)
        Quartz.CGEventSetFlags(event, flags)
        Quartz.CGEventSetIntegerValueField(event, Quartz.kCGEventSourceUserData, OWN_EVENT)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)


# ---------------------------------------------------------------------- backend


class MacBackend:
    def list_apps(self) -> list[tuple[str, str]]:
        return [(app.localizedName() or "", app.bundleIdentifier() or "") for app in _running_apps()]

    def is_recording(self, platform: Platform) -> bool | None:
        button = MIC_BUTTON_PRESETS.get(platform.process_name.strip().lower())
        if not button or not has_accessibility():
            return None
        app = _find_app(platform)
        if app is None:
            return None
        # Searched afresh every time, as on Windows: Claude swaps in a new "Stop dictation"
        # button while dictating, and an old one, if remembered, may keep reading "off".
        ax_app = _ax_app(app)
        if _find(ax_app, _BUTTON_ROLES, button.stop, _MIC_SEARCH_SECONDS) is not None:
            return True
        return self._state(_find(ax_app, _BUTTON_ROLES, button.start, _MIC_SEARCH_SECONDS))

    @staticmethod
    def _state(button: Any | None) -> bool | None:
        value = _get(button, "AXValue") if button is not None else None
        return bool(value) if isinstance(value, (bool, int)) else None

    def warm(self, platform: Platform) -> None:
        if not has_accessibility():
            return
        app = _find_app(platform)
        if app is None:
            return
        if platform.input_name:
            found = _find(_ax_app(app), _TEXT_ROLES, (platform.input_name,)) is not None
            log.info("%s: text box %r %s", platform.name, platform.input_name, "ready" if found else "not found")
        self.is_recording(platform)

    def test(self, platform: Platform) -> str:
        app, ax_app = self._open(platform)
        app.unhide()
        self._restore_windows(ax_app)
        if not _bring_to_front(ax_app):
            raise ControlError(f"macOS wouldn't let AI Voice Relay switch to {platform.name}.")
        if not platform.input_name:
            return f"Found {platform.name} and brought it to the front."
        if self._focus_text_box(ax_app, platform.input_name):
            return f"Found {platform.name} and focused its text box. The cursor should be blinking in it."
        return f"Found {platform.name}, but not its text box. The mic shortcut may still work."

    def show(self, platform: Platform) -> tuple[Any, bool, list[Any]]:
        app, ax_app = self._open(platform)
        previous = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        was_hidden = bool(app.isHidden())
        if was_hidden:
            app.unhide()
        minimized = self._restore_windows(ax_app)
        if not _bring_to_front(ax_app):
            self._go_back(app, previous, was_hidden, minimized)
            raise ControlError(f"macOS wouldn't let AI Voice Relay switch to {platform.name}.")
        return previous, was_hidden, minimized

    def is_in_front(self, platform: Platform) -> bool:
        app = _find_app(platform)
        front = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        return app is not None and front is not None and front.processIdentifier() == app.processIdentifier()

    def hide(self, platform: Platform, shown: Any) -> None:
        app = _find_app(platform)
        if app is not None:
            self._go_back(app, *shown)

    def press(self, platform: Platform, keys: list[str], step_delay: float, clear: bool = False) -> dict[str, int]:
        timings: dict[str, int] = {}

        def timed(step: str, action: Callable[[], Any]) -> Any:
            start = time.perf_counter()
            result = action()
            timings[step] = round((time.perf_counter() - start) * 1000)
            return result

        app, ax_app = timed("find", lambda: self._open(platform))
        previous = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        in_front = previous is not None and previous.processIdentifier() == app.processIdentifier()
        was_hidden = bool(app.isHidden())
        if was_hidden:
            app.unhide()
        minimized = self._restore_windows(ax_app)
        try:
            if not timed("focus", lambda: _bring_to_front(ax_app)):
                raise ControlError(f"macOS wouldn't let AI Voice Relay switch to {platform.name}.")
            in_text_box = bool(platform.input_name) and timed(
                "textbox", lambda: self._focus_text_box(ax_app, platform.input_name)
            )
            if clear and not in_text_box:
                log.info("%s: text box not found, so its text is left as it is", platform.name)
            for combo in [*filter(None, keys), *(_CLEAR_COMBOS if clear and in_text_box else ())]:
                time.sleep(step_delay)
                _tap(combo)
        finally:
            time.sleep(step_delay)
            if platform.after == "minimize":
                minimized = list(_get(ax_app, "AXWindows") or ())
            if platform.after != "stay" and not in_front:  # already in the app: switch nothing
                self._go_back(app, previous, was_hidden, minimized)
        return timings

    def _open(self, platform: Platform) -> tuple[Any, Any]:
        if not has_accessibility():
            raise ControlError("AI Voice Relay needs permission: System Settings > Privacy & Security > Accessibility.")
        app = _find_app(platform)
        if app is None:
            raise not_open_error(platform)
        return app, _ax_app(app)

    @staticmethod
    def _restore_windows(ax_app: Any) -> list[Any]:
        """If every window is minimized, bring the first one back. Returns what to minimize again."""
        windows = list(_get(ax_app, "AXWindows") or ())
        if not windows or not all(_get(window, "AXMinimized") for window in windows):
            return []
        _set(windows[0], "AXMinimized", False)
        return windows[:1]

    @staticmethod
    def _focus_text_box(ax_app: Any, name: str) -> bool:
        box = _find(ax_app, _TEXT_ROLES, (name,))
        if box is None:
            log.info("Text box %r not found", name)
            return False
        return _set(box, "AXFocused", True)

    @staticmethod
    def _go_back(app: Any, previous: Any, was_hidden: bool, minimize: list[Any]) -> None:
        for window in minimize:
            _set(window, "AXMinimized", True)
        if was_hidden:
            app.hide()
        if previous is not None and previous.processIdentifier() != app.processIdentifier():
            _bring_to_front(AX.AXUIElementCreateApplication(previous.processIdentifier()))
