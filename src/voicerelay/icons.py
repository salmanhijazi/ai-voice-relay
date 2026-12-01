"""The AI Voice Relay microphone icon, drawn in code so the project ships no image files.

The same artwork is used for the tray icon (coloured by state) and for the
title bar and taskbar of AI Voice Relay's own windows.
"""

from __future__ import annotations

import sys
import tkinter as tk

from PIL import Image, ImageDraw, ImageTk

from voicerelay.engine import State

APP_USER_MODEL_ID = "AIVoiceRelay.App"  # also set on the installer's shortcuts (installer.iss)

_STATE_COLORS: dict[State, tuple[int, int, int]] = {
    State.READY: (84, 110, 122),
    State.RECORDING: (211, 47, 47),
    State.PAUSED: (158, 158, 158),
}


def draw_icon(state: State = State.READY, size: int = 64) -> Image.Image:
    """A round badge with a white microphone; crossed out when paused."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((2, 2, size - 2, size - 2), fill=(*_STATE_COLORS[state], 255))

    s = size / 64  # artwork is designed on a 64 px grid
    white = (255, 255, 255, 255)
    line = max(1, round(3 * s))
    draw.rounded_rectangle((25 * s, 12 * s, 39 * s, 38 * s), radius=7 * s, fill=white)  # capsule
    draw.arc((18 * s, 22 * s, 46 * s, 46 * s), start=0, end=180, fill=white, width=line)  # holder
    draw.line((32 * s, 46 * s, 32 * s, 52 * s), fill=white, width=line)  # stem
    draw.line((24 * s, 52 * s, 40 * s, 52 * s), fill=white, width=line)  # base
    if state is State.PAUSED:
        draw.line((16 * s, 16 * s, 48 * s, 48 * s), fill=white, width=max(1, round(4 * s)))
    return img


def set_app_identity() -> None:
    """Give the process its own taskbar identity on Windows.

    Without this, Windows groups AI Voice Relay's windows under python.exe and shows
    the Python icon in the taskbar. Must run before the first window is created.
    """
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)


def apply_window_icon(root: tk.Tk) -> None:
    """Use the microphone icon for every Tk window (title bar, taskbar, Alt+Tab).

    ``iconphoto(True, ...)`` makes it the default for windows created later too,
    including dialogs. The PhotoImages are kept on ``root`` so Tk can't lose them
    to garbage collection.
    """
    images = [ImageTk.PhotoImage(draw_icon(State.READY, size), master=root) for size in (16, 32, 48, 64, 256)]
    root.iconphoto(True, *images)
    root._voicerelay_icons = images  # type: ignore[attr-defined]
