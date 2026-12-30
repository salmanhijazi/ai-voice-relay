"""Settings model and persistence.

Settings live in a JSON file in the user's config folder (on Windows,
``%APPDATA%\\AI Voice Relay\\config.json``). Set ``VOICERELAY_HOME`` to use another
folder, e.g. for testing.

Key combinations are stored in pynput's hotkey format: modifiers and special
keys in angle brackets, joined with ``+`` (``"<ctrl>+<alt>+1"``, ``"<f9>"``).
"""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

APP_NAME = "AI Voice Relay"

# How a message is sent after the mic is stopped: stored value -> key combo to press.
SUBMIT_COMBOS = {
    "enter": "<enter>",
    "ctrl+enter": "<ctrl>+<enter>",
    "shift+enter": "<shift>+<enter>",
    "cmd+enter": "<cmd>+<enter>",
    "none": None,  # only stop the mic
}
SUBMIT_LABELS = {
    "enter": "Enter",
    "ctrl+enter": "Ctrl + Enter",
    "shift+enter": "Shift + Enter",
    "cmd+enter": "Cmd + Enter",
    "none": "Don't send (only stop the mic)",
}
# Options offered in Settings, in display order (Cmd only exists on macOS).
SUBMIT_KEYS = [k for k in SUBMIT_COMBOS if k != "cmd+enter" or sys.platform == "darwin"]

# What happens to the app's window after AI Voice Relay has pressed its keys.
AFTER_LABELS = {
    "previous": "Switch back to my previous window",
    "minimize": "Minimize the app",
    "stay": "Leave the app in front",
}

# Accessible names of the chat box in apps we know (process name -> text box name).
# AI Voice Relay focuses that box before pressing the mic shortcut.
# Contributions welcome: add the apps you use.
TEXT_BOX_PRESETS = {
    "claude": "Prompt",
}


@dataclass(frozen=True)
class MicButton:
    """Accessible names of an app's mic button. Include old names: apps rename them."""

    stop: tuple[str, ...]  # shown only while dictating: finding one means the mic is on
    start: tuple[str, ...]  # shown otherwise: its on/off state is read, if it has one


# The mic button of apps we know (process name -> its names). AI Voice Relay looks for it to
# know whether the app is really dictating, e.g. when the user started or stopped the mic
# inside the app itself.
MIC_BUTTON_PRESETS = {
    "claude": MicButton(stop=("Stop dictation",), start=("Dictate", "Press and hold to record")),
}


def config_dir() -> Path:
    override = os.environ.get("VOICERELAY_HOME")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home())
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / APP_NAME


def config_path() -> Path:
    return config_dir() / "config.json"


def log_path() -> Path:
    return config_dir() / "voicerelay.log"


@dataclass
class Platform:
    """An app whose built-in dictation AI Voice Relay starts, stops and sends."""

    name: str = "New platform"
    enabled: bool = True
    # Windows: executable name without ".exe" (e.g. "claude"). macOS: application name.
    process_name: str = ""
    # Global hotkey that toggles dictation for this app.
    hotkey: str = ""
    # The app's own shortcut that turns its microphone on and off.
    mic_keys: str = "<ctrl>+d"
    # One of SUBMIT_COMBOS.
    submit_key: str = "enter"
    # One of AFTER_LABELS.
    after: str = "previous"
    # Optional global hotkey that brings the app to the front (e.g. to pick a chat), and back.
    show_hotkey: str = ""
    # Advanced, not shown in Settings: only use windows whose title contains this text.
    window_title: str = ""
    # Advanced, not shown in Settings: accessible name of the text box to focus
    # before the mic shortcut. Filled in from TEXT_BOX_PRESETS for known apps.
    input_name: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Platform:
        return cls(**_known_fields(cls, data))


def default_platforms() -> list[Platform]:
    return [
        Platform(
            name="Claude",
            process_name="claude",
            hotkey="<ctrl>+<alt>+1",
            mic_keys="<ctrl>+d",
            input_name=TEXT_BOX_PRESETS["claude"],
        ),
        Platform(
            name="Codex",
            enabled=False,  # its dictation shortcut has to be set in Settings first
            process_name="codex",
            hotkey="<ctrl>+<alt>+2",
            mic_keys="",
        ),
    ]


@dataclass
class Settings:
    # Stops dictation without sending; the text stays in the app's text box.
    cancel_hotkey: str = "<ctrl>+<alt>+x"
    sounds: bool = True
    # A small "Listening in <app>" label on screen while dictating.
    listening_indicator: bool = True
    # Pause between AI Voice Relay's own steps. Raise it if an app misses keys.
    step_delay_ms: int = 40
    platforms: list[Platform] = field(default_factory=default_platforms)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Settings:
        data = dict(data)
        platforms = [Platform.from_dict(p) for p in data.pop("platforms", [])]
        return cls(**_known_fields(cls, data), platforms=platforms)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def find_platform(self, name: str) -> Platform | None:
        return next((p for p in self.platforms if p.name == name), None)


def _known_fields(cls: type, data: dict[str, Any]) -> dict[str, Any]:
    """Drop keys the dataclass doesn't know, so old or hand-edited configs still load."""
    names = {f.name for f in fields(cls)}
    unknown = sorted(set(data) - names - {"platforms"})
    if unknown:
        log.warning("Ignoring unknown %s settings: %s", cls.__name__, ", ".join(unknown))
    return {k: v for k, v in data.items() if k in names and k != "platforms"}


def load_settings(path: Path | None = None) -> Settings:
    """Load settings, creating the file with defaults on first run.

    A broken file is left untouched (so the user can fix it) and defaults are used.
    """
    path = path or config_path()
    if not path.exists():
        settings = Settings()
        save_settings(settings, path)
        log.info("Created default config at %s", path)
        return settings
    try:
        return Settings.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        log.error("Could not read %s (%s); using defaults", path, exc)
        return Settings()


def save_settings(settings: Settings, path: Path | None = None) -> None:
    """Write settings atomically, so a crash can't leave a half-written file."""
    path = path or config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(settings.to_dict(), indent=2), encoding="utf-8")
    os.replace(tmp, path)
