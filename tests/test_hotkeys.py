import sys

import pytest
from pynput import keyboard

from voicerelay.hotkey_field import format_hotkey, key_token
from voicerelay.hotkeys import _normalize, parse_hotkey


@pytest.mark.parametrize(
    ("combo", "expected"),
    [
        ("<ctrl>+<alt>+1", "Ctrl + Alt + 1"),
        ("<ctrl>+d", "Ctrl + D"),
        ("<f9>", "F9"),
        ("<ctrl>+<shift>+<page_up>", "Ctrl + Shift + Page Up"),
        ("", ""),
    ],
)
def test_format_hotkey(combo, expected):
    assert format_hotkey(combo) == expected


def test_left_and_right_modifiers_are_the_same_key():
    assert _normalize(keyboard.Key.ctrl_l) == _normalize(keyboard.Key.ctrl_r) == keyboard.Key.ctrl


def test_hotkeys_compare_regardless_of_modifier_order():
    assert parse_hotkey("<ctrl>+<alt>+1") == parse_hotkey("<alt>+<ctrl>+1")


def test_invalid_hotkey_raises():
    with pytest.raises(ValueError):
        parse_hotkey("<ctrl>+<notakey>")


@pytest.mark.skipif(sys.platform != "win32", reason="virtual-key codes are Windows-specific")
class TestWindowsKeys:
    def test_ctrl_letter_matches_despite_control_character(self):
        # With Ctrl held, Windows reports "c" as "\x03"; the virtual-key code still says C.
        pressed = keyboard.KeyCode(vk=0x43, char="\x03")
        assert _normalize(pressed) == _normalize(keyboard.KeyCode.from_char("c"))

    @pytest.mark.parametrize(
        ("keysym", "keycode", "expected"),
        [
            ("exclam", 0x31, "1"),  # Shift+1 records as 1
            ("D", 0x44, "d"),
            ("F9", 0x78, "<f9>"),
            ("comma", 0xBC, ","),
            ("space", 0x20, "<space>"),
        ],
    )
    def test_key_token(self, keysym, keycode, expected):
        assert key_token(keysym, keycode) == expected
