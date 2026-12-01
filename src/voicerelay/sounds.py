"""Short audio cues, so you know what happened without looking at the screen."""

from __future__ import annotations

import subprocess
import sys
import threading
from enum import Enum


class Cue(Enum):
    START = "start"
    SEND = "send"
    CANCEL = "cancel"
    ERROR = "error"


# Windows: (frequency Hz, duration ms) beeps.
_TONES = {
    Cue.START: [(880, 80)],
    Cue.SEND: [(660, 60), (990, 80)],
    Cue.CANCEL: [(520, 70), (390, 100)],
    Cue.ERROR: [(220, 250)],
}

# macOS: built-in system sounds.
_MAC_SOUNDS = {Cue.START: "Tink", Cue.SEND: "Pop", Cue.CANCEL: "Bottle", Cue.ERROR: "Basso"}


def play(cue: Cue) -> None:
    """Play a cue in the background; never blocks and never raises."""
    threading.Thread(target=_play, args=(cue,), name="sound", daemon=True).start()


def _play(cue: Cue) -> None:
    try:
        if sys.platform == "win32":
            import winsound

            for frequency, duration in _TONES[cue]:
                winsound.Beep(frequency, duration)
        elif sys.platform == "darwin":
            sound = f"/System/Library/Sounds/{_MAC_SOUNDS[cue]}.aiff"
            subprocess.run(["afplay", sound], check=False)
    except Exception:
        pass  # sounds are a nicety; never let them break anything
