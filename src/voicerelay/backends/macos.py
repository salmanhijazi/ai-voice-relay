"""macOS backend, using AppleScript through ``osascript``.

Status: experimental and untested. Reports and fixes from Mac users are very welcome.

macOS only lets apps send keystrokes with Accessibility permission: allow the
app that runs AI Voice Relay (e.g. Terminal) under System Settings > Privacy &
Security > Accessibility.
"""

from __future__ import annotations

import subprocess
import time

from voicerelay.backends import ControlError
from voicerelay.config import Platform

_MODIFIERS = {"ctrl": "control down", "alt": "option down", "shift": "shift down", "cmd": "command down"}
_KEY_CODES = {"enter": 36, "space": 49, "tab": 48, "esc": 53}


def _osascript(script: str) -> str:
    result = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise ControlError(result.stderr.strip() or "AppleScript failed")
    return result.stdout.strip()


def _quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _keystroke_script(combo: str) -> str:
    """Translate a pynput combo such as ``"<cmd>+d"`` into a System Events command."""
    *modifiers, key = [part.strip().strip("<>").lower() for part in combo.split("+") if part.strip()]
    action = f"key code {_KEY_CODES[key]}" if key in _KEY_CODES else f"keystroke {_quote(key)}"
    using = [_MODIFIERS[m] for m in modifiers if m in _MODIFIERS]
    if using:
        action += " using {" + ", ".join(using) + "}"
    return f'tell application "System Events" to {action}'


def _app_name(platform: Platform) -> str:
    app = platform.process_name.strip()
    if not app:
        raise ControlError(f"{platform.name}: set the application name in Settings.")
    return app


class MacBackend:
    def list_apps(self) -> list[tuple[str, str]]:
        names = _osascript(
            'tell application "System Events" to get name of every application process whose background only is false'
        )
        return [(name.strip(), name.strip()) for name in names.split(",") if name.strip()]

    def is_recording(self, platform: Platform) -> bool | None:
        return None  # unknown: the engine relies on its own record of what it pressed

    def warm(self, platform: Platform) -> None:
        pass  # nothing to prepare

    def test(self, platform: Platform) -> str:
        _osascript(f"tell application {_quote(_app_name(platform))} to activate")
        return f"Brought {platform.name} to the front."

    def press(self, platform: Platform, keys: list[str], step_delay: float) -> dict[str, int]:
        app = _app_name(platform)
        previous = _osascript(
            'tell application "System Events" to get name of first application process whose frontmost is true'
        )
        _osascript(f"tell application {_quote(app)} to activate")
        try:
            time.sleep(max(step_delay, 0.2))  # activation is asynchronous on macOS
            for combo in filter(None, keys):
                _osascript(_keystroke_script(combo))
                time.sleep(step_delay)
        finally:
            if platform.after == "minimize":
                _osascript(f'tell application "System Events" to set visible of process {_quote(app)} to false')
            elif platform.after == "previous" and previous and previous != app:
                _osascript(f'tell application "System Events" to set frontmost of process {_quote(previous)} to true')
        return {}
