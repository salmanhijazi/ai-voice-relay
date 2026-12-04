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
        ("<media_volume_mute>", "Volume Mute"),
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


def test_fires_once_per_press_and_hides_the_release_too():
    fired = []
    manager = HotkeyManager()
    manager.add("<mouse5>", lambda: fired.append(1))
    assert manager.mouse_button_down("mouse5") is True
    assert manager.mouse_button_down("mouse5") is True  # e.g. a repeat: still one press
    assert manager.mouse_button_up("mouse5") is True  # its release is hidden too
    assert manager.mouse_button_up("mouse5") is False
    assert fired == [1]


def test_conditional_hotkey_fires_only_when_allowed():
    fired, allowed = [], []
    manager = HotkeyManager()
    manager.add("<mouse4>", lambda: fired.append(1), when=lambda: bool(allowed))
    assert manager.mouse_button_down("mouse4") is False  # not hidden: the button does its usual job
    manager.mouse_button_up("mouse4")
    allowed.append(True)
    assert manager.mouse_button_down("mouse4") is True
    assert fired == [1]


class FakeHook:
    """Feeds the Windows hook raw key events, as a volume knob or keyboard sends them,
    on a clock the test moves, and counts the menu-mask taps it would send."""

    def __init__(self, monkeypatch):
        from voicerelay import hotkeys

        self.now = 0.0
        self.masks = 0
        monkeypatch.setattr(hotkeys, "_clock", lambda: self.now)
        monkeypatch.setattr(hotkeys, "_mask_menu_key", self.mask)

    def mask(self):
        self.masks += 1

    class SuppressedError(Exception):
        pass

    def suppress_event(self):
        raise self.SuppressedError  # as pynput does: nothing after it in the hook runs

    def event(self, manager, vk, down=True):
        """Returns whether the hook hid the event from other apps."""
        manager._listener = self
        self.now += 0.03
        try:
            manager._win32_filter(0x100 if down else 0x101, type("Data", (), {"vkCode": vk})())
        except self.SuppressedError:
            return True
        return False


@pytest.fixture
def hook(monkeypatch):
    return FakeHook(monkeypatch)


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows keyboard hook")
class TestWindowsHook:
    def test_volume_key_hotkey_is_hidden(self, hook):
        fired = []
        manager = HotkeyManager()
        manager.add("<media_volume_mute>", lambda: fired.append(1))
        assert hook.event(manager, 0xAD) is True  # so it doesn't also mute
        assert hook.event(manager, 0xAD) is True  # held: auto-repeat
        assert hook.event(manager, 0xAD, down=False) is True
        assert fired == [1]

    def test_volume_up_works_normally_unless_the_hotkey_is_active(self, hook):
        active = []
        manager = HotkeyManager()
        manager.add("<media_volume_up>", lambda: None, when=lambda: bool(active))
        assert hook.event(manager, 0xAF) is False
        hook.event(manager, 0xAF, down=False)
        active.append(True)
        assert hook.event(manager, 0xAF) is True

    def test_letter_hotkey_and_its_repeats_are_hidden(self, hook):
        fired = []
        manager = HotkeyManager()
        manager.add("<ctrl>+<alt>+s", lambda: fired.append(1))
        for vk in (0xA2, 0xA4):  # left Ctrl, left Alt
            assert hook.event(manager, vk) is False  # modifiers are never hidden
        assert hook.event(manager, 0x53) is True  # the app in front never gets Ctrl+Alt+S
        hook.now += 0.5  # the keyboard's repeat delay
        assert hook.event(manager, 0x53) is True
        assert hook.event(manager, 0x53, down=False) is True
        assert fired == [1]
        assert hook.masks == 1  # letting go of Alt won't open the window's menu

    def test_no_mask_needed_without_alt_or_win(self, hook):
        manager = HotkeyManager()
        manager.add("<ctrl>+<f9>", lambda: None)
        hook.event(manager, 0xA2)
        assert hook.event(manager, 0x78) is True
        assert hook.masks == 0

    def test_repeats_stay_hidden_after_relay_lets_go_of_ctrl_and_alt(self, hook):
        # Before pressing the app's keys, AI Voice Relay sends key-ups for the held Ctrl and
        # Alt. The keyboard then repeats S on its own: that must not type "s" anywhere.
        fired = []
        manager = HotkeyManager()
        manager.add("<ctrl>+<alt>+s", lambda: fired.append(1))
        for vk in (0xA2, 0xA4, 0x53):
            hook.event(manager, vk)
        hook.event(manager, 0xA2, down=False)
        hook.event(manager, 0xA4, down=False)
        assert hook.event(manager, 0x53) is True
        assert hook.event(manager, 0x53) is True
        assert fired == [1]

    def test_knob_tap_fires_the_hotkey(self, hook):
        # What a Razer knob mapped to Ctrl+Alt+S sends, all within a few ms.
        fired = []
        manager = HotkeyManager()
        manager.add("<ctrl>+<alt>+s", lambda: fired.append(1))
        hidden = [
            hook.event(manager, vk, down)
            for vk, down in ((0xA2, True), (0xA4, True), (0x53, True), (0x53, False), (0xA2, False), (0xA4, False))
        ]
        assert hidden == [False, False, True, True, False, False]  # only the S
        assert fired == [1]
        assert hook.event(manager, 0x53) is False  # S alone afterwards is just S


@pytest.mark.skipif(sys.platform == "darwin", reason="needs the Accessibility permission on macOS")
def test_listeners_start_and_stop():
    manager = HotkeyManager()
    manager.add("<ctrl>+<alt>+<f24>", lambda: None)
    manager.add("<ctrl>+<shift>+<alt>+<mouse4>", lambda: None)
    manager.start()
    assert manager._listener is not None and manager._mouse_listener is not None
    manager.stop()


def test_only_the_most_specific_hotkey_fires():
    fired = []
    manager = HotkeyManager()
    manager.add("<mouse4>", lambda: fired.append("show"))
    manager.add("<ctrl>+<mouse4>", lambda: fired.append("dictate"))
    manager._on_press(keyboard.Key.ctrl_l)
    manager.mouse_button_down("mouse4")
    manager.mouse_button_up("mouse4")
    manager._on_release(keyboard.Key.ctrl_l)
    manager.mouse_button_down("mouse4")
    assert fired == ["dictate", "show"]


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows keyboard hook")
class TestWindowsHookMatching:
    def test_extra_modifier_picks_the_longer_hotkey(self, hook):
        fired = []
        manager = HotkeyManager()
        manager.add("<ctrl>+<alt>+s", lambda: fired.append("claude"))
        manager.add("<ctrl>+<alt>+<shift>+s", lambda: fired.append("codex"))
        for vk in (0xA2, 0xA4, 0xA0, 0x53):  # Ctrl, Alt, Shift, S
            hook.event(manager, vk)
        assert fired == ["codex"]

    def test_a_missed_release_doesnt_swallow_the_next_keystroke(self, hook):
        fired = []
        manager = HotkeyManager()
        manager.add("<ctrl>+<alt>+s", lambda: fired.append(1))
        for vk in (0xA2, 0xA4, 0x53):
            hook.event(manager, vk)
        # The lock screen takes all three releases; only Ctrl and Alt are seen coming up later.
        hook.now += 10
        hook.event(manager, 0xA2, down=False)
        hook.event(manager, 0xA4, down=False)
        assert hook.event(manager, 0x53) is False  # a plain "s" reaches the app
        assert fired == [1]
