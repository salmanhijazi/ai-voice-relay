"""A small "Listening in <app>" label shown on screen while dictating.

The tray icon turns red while dictating, but Windows hides tray icons in the
overflow by default and doesn't let an app bring its own icon out. This label sits
at the bottom centre of the main display, just above the taskbar (or the Dock).
It stays on top, never takes focus, and clicks pass through it.

It follows the engine's status, which follows the app's real mic where it can be
read, so the label means the app is listening, not just that a hotkey was pressed.
It also shows how long you've been talking, and on Windows a few bars that move
with your voice (from Windows' own mic meter, see ``mic_level``): dots while you're
quiet.

The label is drawn here with Pillow and shown on the Tk thread by ``layered_window``
(Windows) or ``macos.overlay`` (macOS).
"""

from __future__ import annotations

import contextlib
import functools
import logging
import os
import sys
import time
from collections import deque
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from voicerelay.engine import State, Status
from voicerelay.icons import draw_icon
from voicerelay.mic_level import LevelScale, MicMeter

log = logging.getLogger(__name__)

_SUPERSAMPLE = 4  # drawn 4x larger and shrunk, for smooth edges
_FRAME_MS = 66  # about 15 frames a second while shown
BARS = 9  # voice bars; the newest is on the right

Schedule = Callable[[int, Callable[[], None]], Any]  # like Tk's ``after(ms, fn)``


if sys.platform == "darwin":
    _SF = "/System/Library/Fonts/SFNS.ttf"  # San Francisco, a variable font: the weight is picked below
    _FONTS = {"semibold": (_SF, "Semibold"), "regular": (_SF, "Regular")}
else:
    _WINDOWS_FONTS = Path(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    _FONTS = {
        "semibold": (str(_WINDOWS_FONTS / "seguisb.ttf"), None),
        "regular": (str(_WINDOWS_FONTS / "segoeui.ttf"), None),
    }


def is_supported() -> bool:
    return sys.platform in ("win32", "darwin")


@functools.lru_cache(maxsize=8)
def _font(weight: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path, variation = _FONTS[weight]
    try:
        font = ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.load_default(size)
    if variation:
        try:
            font.set_variation_by_name(variation)
        except (OSError, ValueError):
            pass  # no such weight in this version of the font: its default weight will do
    return font


def format_elapsed(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02}:{secs:02}" if hours else f"{minutes}:{secs:02}"


@functools.lru_cache(maxsize=8)
def _base(text: str, scale: float, timer: bool, bars: bool) -> tuple[Image.Image, int, int]:
    """The pill with badge and text, at supersampled size, plus where the timer and the bars go."""
    k = scale * _SUPERSAMPLE
    font = _font("semibold", round(13 * k))
    small = _font("regular", round(13 * k))
    height = round(40 * k)
    pad, badge, gap, end = round(8 * k), round(24 * k), round(10 * k), round(16 * k)
    x = pad + badge + gap + round(font.getlength(text))
    timer_x = x + gap
    if timer:
        x = timer_x + round(small.getlength("00:00"))  # digits are all the same width
    bars_x = x + gap
    if bars:
        x = bars_x + round((BARS * 3 + (BARS - 1) * 2.5) * k)
    width = x + end

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(
        (0, 0, width - 1, height - 1),
        radius=height // 2,
        fill=(32, 32, 32, 242),
        outline=(255, 255, 255, 38),
        width=max(1, round(k)),
    )
    img.alpha_composite(draw_icon(State.RECORDING, size=badge), (pad, (height - badge) // 2))
    draw.text((pad + badge + gap, height / 2), text, font=font, fill=(255, 255, 255, 255), anchor="lm")
    return img, timer_x, bars_x


def render_label(
    text: str, scale: float = 1.0, elapsed: float | None = None, levels: Sequence[float] | None = None
) -> Image.Image:
    """The label as an RGBA image: a dark pill with the red mic badge and the text,
    then the time so far (if ``elapsed``) and voice bars (if ``levels``, each 0..1)."""
    base, timer_x, bars_x = _base(text, scale, elapsed is not None, levels is not None)
    img = base.copy()
    draw = ImageDraw.Draw(img)
    k = scale * _SUPERSAMPLE
    middle = img.height / 2
    if elapsed is not None:
        small = _font("regular", round(13 * k))
        draw.text((timer_x, middle), format_elapsed(elapsed), font=small, fill=(255, 255, 255, 170), anchor="lm")
    if levels is not None:
        width, step, tallest = 3 * k, 5.5 * k, 18 * k
        padded = [0.0] * (BARS - len(levels)) + list(levels)[-BARS:]
        for i, level in enumerate(padded):
            left = bars_x + i * step
            h = max(width, level * tallest)  # quiet: a round dot
            draw.rounded_rectangle(
                (left, middle - h / 2, left + width, middle + h / 2), radius=width / 2, fill=(255, 255, 255, 220)
            )
    return img.resize((round(img.width / _SUPERSAMPLE), round(img.height / _SUPERSAMPLE)), Image.Resampling.LANCZOS)


class ListeningIndicator:
    """Shows the label while the status is recording and the setting is on.

    ``schedule`` (Tk's ``after``) drives the timer and the voice bars; without it the
    label is drawn once per status change.
    """

    def __init__(self, schedule: Schedule | None = None, meter: MicMeter | None = None) -> None:
        self._schedule = schedule
        self._meter = meter or MicMeter()
        self._window: Any = None
        self._failed = False
        self._status: Status | None = None  # the status being shown, or None when hidden
        self._levels: deque[float] = deque(maxlen=BARS)
        self._scale = LevelScale()
        self._ticking = False

    def update(self, status: Status, enabled: bool) -> None:
        """Call on the Tk thread whenever the status or the setting changes."""
        if not is_supported() or self._failed:
            return
        if enabled and status.state is State.RECORDING:
            if self._status is None or self._status.target != status.target:
                self._levels.clear()
                self._scale = LevelScale()  # a new session: learn the room afresh
                self._meter.reset()  # the default mic may have changed since last time
            self._status = status
            self._guarded(self._draw)
            if self._schedule and not self._ticking:
                self._ticking = True
                self._schedule(_FRAME_MS, self._tick)
        else:
            self._status = None
            if self._window is not None:
                self._guarded(self._window.hide)

    def close(self) -> None:
        self._status = None
        if self._window is not None:
            self._window.destroy()
            self._window = None

    def _tick(self) -> None:
        if self._status is None or self._failed or self._schedule is None:
            self._ticking = False
            return
        self._guarded(self._draw)
        self._schedule(_FRAME_MS, self._tick)

    def _draw(self) -> None:
        status = self._status
        if status is None:
            return
        if self._window is None:
            self._window = _new_window()
        peak = self._meter.peak()
        if peak is not None:
            self._levels.append(self._scale(peak))
        text = f"Listening in {status.target}"
        elapsed = time.monotonic() - status.since if status.since is not None else None
        levels = list(self._levels) if peak is not None or self._levels else None
        self._window.show(lambda scale: render_label(text, scale, elapsed, levels))

    def _guarded(self, fn: Callable[[], None]) -> None:
        try:
            fn()
        except Exception:
            # Cosmetic: never let it break dictation. Give up on it for this run.
            log.exception("Could not show the listening indicator")
            self._failed = True
            if self._window is not None:
                with contextlib.suppress(Exception):  # already failing; the error is logged above
                    self._window.hide()


def _new_window() -> Any:
    if sys.platform == "darwin":
        from voicerelay.macos.overlay import OverlayPanel

        return OverlayPanel()
    from voicerelay.layered_window import LayeredWindow

    return LayeredWindow()
