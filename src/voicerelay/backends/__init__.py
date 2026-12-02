"""Operating-system backends: find an app's window, bring it forward, press keys.

Each backend implements the :class:`Backend` protocol. :func:`get_backend`
returns the one for the current OS.
"""

from __future__ import annotations

import sys
from typing import Protocol

from voicerelay.config import Platform


class ControlError(Exception):
    """An expected failure, such as the app not being open.

    The message is shown to the user as-is, so keep it plain and actionable.
    """


class Backend(Protocol):
    def press(self, platform: Platform, keys: list[str], step_delay: float) -> dict[str, int]:
        """Bring the app forward, press each key combo in order, then apply ``platform.after``.

        Returns how long each step took, in milliseconds, for the log.
        """
        ...

    def test(self, platform: Platform) -> str:
        """Bring the app forward and focus its text box without pressing anything.

        Leaves the app in front so the user can see the result. Returns a message
        for the user; raises :class:`ControlError` on failure.
        """
        ...

    def is_recording(self, platform: Platform) -> bool | None:
        """Whether the app's mic is on right now, or None if that can't be told.

        Called on every hotkey press and about once a second while dictating, so
        it must be quick. Must not raise for an app that isn't open: return None.
        """
        ...

    def warm(self, platform: Platform) -> None:
        """Do slow one-time preparation, so the first real press is fast. Optional work."""
        ...

    def list_apps(self) -> list[tuple[str, str]]:
        """Running apps that have a window, as ``(process_name, window_title)``."""
        ...


def not_open_error(platform: Platform) -> ControlError:
    return ControlError(
        f"{platform.name} isn't open (no window for '{platform.process_name or platform.window_title}')."
    )


def get_backend() -> Backend:
    if sys.platform == "win32":
        from voicerelay.backends.windows import WindowsBackend

        return WindowsBackend()
    if sys.platform == "darwin":
        from voicerelay.backends.macos import MacBackend

        return MacBackend()
    raise RuntimeError(f"AI Voice Relay doesn't support {sys.platform} yet. Contributions welcome!")
