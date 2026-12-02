import sys

import pytest
from pynput import keyboard

from voicerelay.hotkey_field import format_hotkey, key_token
from voicerelay.hotkeys import HotkeyManager, _normalize, parse_hotkey, split_mouse_button


@pytest.mark.parametrize(
    ("combo", "expected"),
    [
        ("<ctrl>+<alt>+1", "Ctrl + Alt + 1"),
        ("<ctrl>+d", "Ctrl + D"),
        ("<f9>", "F9"),
        ("<ctrl>+<shift>+<page_up>", "Ctrl + Shift + Page Up"),
        ("<mouse5>", "Mouse Button 5"),
        ("<ctrl>+<mouse4>", "Ctrl + Mouse Button 4"),
        ("<mouse3>", "Middle Click"),
        ("", ""),
    ],
)
def test_format_hotkey(combo, expected):
    assert format_hotkey(combo) == expected


@pytest.mark.parametrize("name", ["f9", "f13", "space", "enter", "page_up"])
def test_special_key_hotkeys_fire(name):
    # pynput reports these as Key.f9 when pressed, but parses "<f9>" as a key code.
    fired = []
    manager = HotkeyManager()
    manager.add(f"<{name}>", lambda: fired.append(name))
    manager._on_press(keyboard.Key[name])
    assert fired == [name]


def test_mouse_hotkeys_parse():
    assert parse_hotkey("<mouse5>") == {("mouse", "mouse5")}
    assert parse_hotkey("<ctrl>+<mouse4>") == {keyboard.Key.ctrl, ("mouse", "mouse4")}
    assert parse_hotkey("<mouse4>") != parse_hotkey("<mouse5>")
    assert parse_hotkey("<shift>+<mouse3>") == {keyboard.Key.shift, ("mouse", "mouse3")}


@pytest.mark.parametrize("combo", ["<mouse4>+<mouse5>", "<mouse1>", "<mouse2>", "<scroll>", ""])
def test_unsupported_mouse_hotkeys_raise(combo):
    with pytest.raises(ValueError):
        parse_hotkey(combo)


def test_split_mouse_button():
    assert split_mouse_button("<ctrl>+<alt>+<mouse5>") == ("<ctrl>+<alt>", "mouse5")
    assert split_mouse_button("<ctrl>+1") == ("<ctrl>+1", None)


def test_mouse_button_fires_only_its_hotkeys():
    fired = []
    manager = HotkeyManager()
    manager.add("<mouse5>", lambda: fired.append("forward"))
    manager.add("<ctrl>+<mouse4>", lambda: fired.append("ctrl+back"))
    manager.add("<ctrl>+<alt>+1", lambda: fired.append("keyboard"))

    assert manager.mouse_button_down("mouse5") is True
    assert manager.mouse_button_down("mouse4") is False  # Ctrl isn't held
    manager._on_press(keyboard.Key.ctrl_l)
    assert manager.mouse_button_down("mouse4") is True
    assert fired == ["forward", "ctrl+back"]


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
