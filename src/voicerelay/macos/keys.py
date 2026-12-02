"""Key, modifier and mouse-button codes on macOS.

Plain data with no macOS imports, so it can be tested on any system.

A key code names a physical key on a US keyboard. On other layouts a letter may sit
on a different key; following the active layout is still to do.
"""

from __future__ import annotations

# Character, or special key name as in "<enter>" -> virtual key code.
KEY_CODES: dict[str, int] = {
    "a": 0x00, "s": 0x01, "d": 0x02, "f": 0x03, "h": 0x04, "g": 0x05, "z": 0x06, "x": 0x07,
    "c": 0x08, "v": 0x09, "b": 0x0B, "q": 0x0C, "w": 0x0D, "e": 0x0E, "r": 0x0F, "y": 0x10,
    "t": 0x11, "o": 0x1F, "u": 0x20, "i": 0x22, "p": 0x23, "l": 0x25, "j": 0x26, "k": 0x28,
    "n": 0x2D, "m": 0x2E,
    "1": 0x12, "2": 0x13, "3": 0x14, "4": 0x15, "6": 0x16, "5": 0x17, "9": 0x19, "7": 0x1A,
    "8": 0x1C, "0": 0x1D,
    "=": 0x18, "-": 0x1B, "]": 0x1E, "[": 0x21, "'": 0x27, ";": 0x29, "\\": 0x2A, ",": 0x2B,
    "/": 0x2C, ".": 0x2F, "`": 0x32,
    "enter": 0x24, "tab": 0x30, "space": 0x31, "backspace": 0x33, "esc": 0x35, "caps_lock": 0x39,
    "home": 0x73, "page_up": 0x74, "delete": 0x75, "end": 0x77, "page_down": 0x79,
    "left": 0x7B, "right": 0x7C, "down": 0x7D, "up": 0x7E,
    "f1": 0x7A, "f2": 0x78, "f3": 0x63, "f4": 0x76, "f5": 0x60, "f6": 0x61, "f7": 0x62,
    "f8": 0x64, "f9": 0x65, "f10": 0x6D, "f11": 0x67, "f12": 0x6F, "f13": 0x69, "f14": 0x6B,
    "f15": 0x71, "f16": 0x6A, "f17": 0x40, "f18": 0x4F, "f19": 0x50, "f20": 0x5A,
}  # fmt: skip
KEY_NAMES: dict[int, str] = {code: name for name, code in KEY_CODES.items()}

# Modifier name -> bit in an event's flags (kCGEventFlagMask...).
MODIFIER_FLAGS = {"shift": 0x20000, "ctrl": 0x40000, "alt": 0x80000, "cmd": 0x100000}

# Mouse button number in an event -> hotkey token. 0 and 1 are left and right click.
MOUSE_TOKENS = {2: "mouse3", 3: "mouse4", 4: "mouse5"}


def modifiers_from_flags(flags: int) -> set[str]:
    return {name for name, bit in MODIFIER_FLAGS.items() if flags & bit}


def parse_combo(combo: str) -> tuple[int, int]:
    """``"<cmd>+d"`` -> ``(flags, key code)``. Raises ValueError if it can't be typed."""
    *modifiers, key = [part.strip().strip("<>").lower() for part in combo.split("+")]
    flags = 0
    for name in modifiers:
        if name not in MODIFIER_FLAGS:
            raise ValueError(f"unknown modifier {name!r} in {combo!r}")
        flags |= MODIFIER_FLAGS[name]
    if key not in KEY_CODES:
        raise ValueError(f"unknown key {key!r} in {combo!r}")
    return flags, KEY_CODES[key]
