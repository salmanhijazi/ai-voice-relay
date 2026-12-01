"""System tray icon: shows the current state and holds the main menu."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pystray

from voicerelay.engine import State, Status
from voicerelay.icons import draw_icon

if TYPE_CHECKING:
    from voicerelay.app import App


class Tray:
    """Wraps a pystray icon. All menu actions are handed to the Tk thread via ``App.call_in_ui``."""

    def __init__(self, app: App) -> None:
        self._status = Status(State.READY)
        menu = pystray.Menu(
            pystray.MenuItem(lambda _item: self._status.describe(), None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Pause",
                lambda: app.call_in_ui(app.toggle_pause),
                checked=lambda _item: app.engine.paused,
            ),
            pystray.MenuItem("Settings...", lambda: app.call_in_ui(app.open_settings), default=True),
            pystray.MenuItem("Open log", lambda: app.call_in_ui(app.open_log)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", lambda: app.call_in_ui(app.quit)),
        )
        self.icon = pystray.Icon("AI Voice Relay", draw_icon(State.READY), "AI Voice Relay - Ready", menu)

    def start(self) -> None:
        self.icon.run_detached()

    def stop(self) -> None:
        self.icon.stop()

    def update(self, status: Status) -> None:
        if status.state is not self._status.state:
            self.icon.icon = draw_icon(status.state)
        self._status = status
        self.icon.title = f"AI Voice Relay - {status.describe()}"[:127]  # Windows tooltip limit
        self.icon.update_menu()

    def notify(self, title: str, message: str) -> None:
        """Show a desktop notification. Best effort: not every system supports them."""
        try:
            self.icon.notify(message[:250], title)
        except Exception:
            pass
