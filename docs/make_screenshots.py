"""Regenerate the README images in docs/images/.

Run on Windows from the repository root:  python docs/make_screenshots.py

Uses default settings (not yours), so no personal configuration ends up in the images.
"""

from __future__ import annotations

import ctypes
import tkinter as tk
from ctypes import wintypes
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageGrab

from voicerelay.config import Settings
from voicerelay.engine import State
from voicerelay.icons import apply_window_icon, draw_icon, set_app_identity
from voicerelay.indicator import render_label
from voicerelay.settings_ui import SettingsWindow

IMAGES = Path(__file__).resolve().parent / "images"
_DWMWA_EXTENDED_FRAME_BOUNDS = 9


def window_bounds(hwnd: int) -> tuple[int, int, int, int]:
    """The visible window rectangle, without the invisible resize borders and shadow."""
    rect = wintypes.RECT()
    ctypes.windll.dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd), _DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rect), ctypes.sizeof(rect)
    )
    return rect.left, rect.top, rect.right, rect.bottom


def capture_settings_window(path: Path) -> None:
    root = tk.Tk()
    root.withdraw()
    apply_window_icon(root)
    window = SettingsWindow(
        root,
        Settings(),
        on_save=lambda settings: None,
        list_apps=lambda: [],
        on_test=lambda platform, on_result: None,
        on_close=lambda: None,
    )
    window.show_test_result(True, "Found Claude and focused its text box. The cursor should be blinking in it.")
    window.win.geometry("+80+80")
    window.win.attributes("-topmost", True)
    for _ in range(20):  # let Tk lay out and paint
        root.update()
        root.after(25)
    hwnd = int(window.win.frame(), 16)
    left, top, right, bottom = window_bounds(hwnd)
    # Inset by a pixel: the frame bounds include an edge row that shows what's behind the window.
    shot = ImageGrab.grab(bbox=(left + 1, top + 1, right - 1, bottom - 2), all_screens=True).convert("RGBA")
    root.destroy()
    # Windows 11 windows have rounded corners; make the corners transparent instead of showing the desktop.
    mask = Image.new("L", shot.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, shot.width - 1, shot.height - 1), radius=10, fill=255)
    shot.putalpha(mask)
    shot.save(path)


def draw_tray_states(path: Path) -> None:
    states = [(State.READY, "Ready"), (State.RECORDING, "Dictating"), (State.PAUSED, "Paused")]
    icon_size, cell, label_height = 96, 180, 44
    image = Image.new("RGBA", (cell * len(states), icon_size + label_height + 24), (255, 255, 255, 0))
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("segoeui.ttf", 24)
    except OSError:
        font = ImageFont.load_default()
    for i, (state, label) in enumerate(states):
        x = i * cell + (cell - icon_size) // 2
        image.alpha_composite(draw_icon(state, icon_size), (x, 12))
        text_width = draw.textlength(label, font=font)
        draw.text((i * cell + (cell - text_width) / 2, icon_size + 20), label, fill=(90, 90, 90, 255), font=font)
    image.save(path)


def draw_listening_label(path: Path) -> None:
    """The on-screen label mid-sentence, at 200% so it stays sharp on high-DPI screens."""
    levels = [0.15, 0.45, 0.8, 0.55, 0.3, 0.7, 1.0, 0.6, 0.35]
    render_label("Listening in Claude", 2.0, 42, levels).save(path)


def main() -> None:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
    set_app_identity()
    IMAGES.mkdir(parents=True, exist_ok=True)
    capture_settings_window(IMAGES / "settings.png")
    draw_tray_states(IMAGES / "tray-states.png")
    draw_listening_label(IMAGES / "listening-label.png")
    print(f"Wrote images to {IMAGES}")


if __name__ == "__main__":
    main()
