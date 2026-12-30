"""The Windows backend's round trip, with every Windows call replaced by a fake."""

import contextlib
import sys

import pytest

from voicerelay.backends import ControlError
from voicerelay.config import Platform

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the Windows backend")

APP, PREVIOUS = 111, 222  # window handles


@pytest.fixture
def windows():
    from voicerelay.backends import windows

    return windows


class FakeLayered:
    """Stands in for Get/SetLayeredWindowAttributes and DwmSetWindowAttribute."""

    def __init__(self, layered=True):
        self.alpha = 255 if layered else None
        self.animations = True

    def get(self, hwnd, key, alpha, flags):
        if self.alpha is None:
            return 0
        alpha._obj.value, flags._obj.value = self.alpha, 2  # LWA_ALPHA
        return 1

    def set(self, hwnd, key, alpha, flags):
        self.alpha = alpha.value if hasattr(alpha, "value") else alpha
        return 1

    def dwm(self, hwnd, attribute, value, size):
        self.animations = not value._obj.value
        return 0


@pytest.fixture
def layered(monkeypatch, windows):
    fake = FakeLayered()
    monkeypatch.setattr(windows.user32, "GetLayeredWindowAttributes", fake.get)
    monkeypatch.setattr(windows.user32, "SetLayeredWindowAttributes", fake.set)
    monkeypatch.setattr(windows.dwmapi, "DwmSetWindowAttribute", fake.dwm)
    return fake


def test_out_of_sight_puts_everything_back_even_after_an_error(windows, layered):
    with pytest.raises(RuntimeError), windows._out_of_sight(APP, transparent=True):
        assert layered.alpha == 0
        assert not layered.animations
        raise RuntimeError("something failed mid-trip")
    assert layered.alpha == 255
    assert layered.animations


def test_out_of_sight_leaves_visible_windows_opaque(windows, layered):
    with windows._out_of_sight(APP, transparent=False):
        assert layered.alpha == 255
        assert not layered.animations
    assert layered.animations


def test_out_of_sight_leaves_ordinary_windows_alone(windows, layered):
    layered.alpha = None  # not a layered window
    with windows._out_of_sight(APP, transparent=True):
        assert layered.alpha is None


class Desktop:
    """Fakes the window functions ``press`` uses, and records what it does."""

    def __init__(self, monkeypatch, windows, *, in_front=False, minimized=False, focus_works=True):
        self.calls = []
        self.front = APP if in_front else PREVIOUS
        self.minimized = minimized
        self.focus_works = focus_works
        self.out_of_sight = []
        monkeypatch.setattr(windows.user32, "GetForegroundWindow", lambda: self.front)
        monkeypatch.setattr(windows, "_is_platform_window", lambda hwnd, platform: hwnd == APP)
        monkeypatch.setattr(windows, "find_window", lambda platform: APP)
        monkeypatch.setattr(windows.win32gui, "IsIconic", lambda hwnd: self.minimized)
        monkeypatch.setattr(windows, "_is_on_screen", lambda hwnd: not self.minimized)
        monkeypatch.setattr(windows, "focus_window", self.focus)
        monkeypatch.setattr(windows, "_out_of_sight", self.hidden)
        monkeypatch.setattr(windows, "release_held_modifiers", lambda: None)
        monkeypatch.setattr(windows.WindowsBackend, "_restore", staticmethod(self.restore))

    def focus(self, hwnd):
        self.minimized = False  # restoring happens even when the switch then fails
        self.calls.append("focus")
        return self.focus_works

    @contextlib.contextmanager
    def hidden(self, hwnd, transparent):
        self.out_of_sight.append(transparent)
        yield

    def restore(self, hwnd, previous, minimize):
        self.calls.append(("back", minimize))


def press(windows, platform=None, *, clear=False, text_box=False):
    """Returns the key combos pressed."""
    backend = windows.WindowsBackend()
    tapped = []
    backend._tap = tapped.append
    backend._ui.focus_text_box = lambda hwnd, name: text_box
    platform = platform or Platform(name="Claude", process_name="claude", input_name="Write your prompt")
    backend.press(platform, ["<ctrl>+d"], 0, clear)
    return tapped


def test_in_front_presses_in_place(monkeypatch, windows):
    desktop = Desktop(monkeypatch, windows, in_front=True)
    press(windows)
    assert desktop.calls == ["focus"]  # no switching back
    assert desktop.out_of_sight == []


def test_minimized_app_goes_out_of_sight_and_is_minimized_again(monkeypatch, windows):
    desktop = Desktop(monkeypatch, windows, minimized=True)
    press(windows)
    assert desktop.out_of_sight == [True]
    assert desktop.calls == ["focus", ("back", True)]


def test_visible_app_stays_opaque(monkeypatch, windows):
    desktop = Desktop(monkeypatch, windows)
    press(windows)
    assert desktop.out_of_sight == [False]
    assert desktop.calls == ["focus", ("back", False)]


def test_stay_leaves_the_app_in_front(monkeypatch, windows):
    desktop = Desktop(monkeypatch, windows)
    press(windows, Platform(name="Claude", process_name="claude", after="stay"))
    assert desktop.calls == ["focus"]


def test_failed_switch_still_minimizes_the_app_again(monkeypatch, windows):
    desktop = Desktop(monkeypatch, windows, minimized=True, focus_works=False)
    with pytest.raises(ControlError):
        press(windows)
    assert desktop.calls == ["focus", ("back", True)]


def test_cancel_clears_the_text_box(monkeypatch, windows):
    Desktop(monkeypatch, windows)
    from pynput import keyboard

    tapped = press(windows, clear=True, text_box=True)
    assert tapped == [keyboard.HotKey.parse(k) for k in ("<ctrl>+d", "<ctrl>+a", "<delete>")]


def test_cancel_clears_nothing_unless_the_text_box_has_focus(monkeypatch, windows):
    Desktop(monkeypatch, windows)
    assert len(press(windows, clear=True, text_box=False)) == 1  # just the mic shortcut


def test_a_window_left_transparent_is_made_visible_at_start(windows, layered):
    layered.alpha, layered.animations = 0, False  # a round trip cut short
    windows._undo_interrupted_trip(APP)
    assert layered.alpha == 255
    assert layered.animations


def test_a_visible_window_is_left_alone_at_start(windows, layered):
    layered.alpha = 200  # the app's own choice
    windows._undo_interrupted_trip(APP)
    assert layered.alpha == 200


@pytest.mark.parametrize(
    ("buttons", "expected"),
    [
        ({"Dictate": 0}, False),
        ({"Press and hold to record": 1}, True),  # what older versions of Claude show
        ({"Stop dictation": 2}, True),  # 2: Windows' answer for a button that has no on/off state
        ({"Dictate": 0, "Stop dictation": 0}, True),  # another pane's idle button doesn't count
        ({"Dictate": 2}, None),  # no on/off state: can't tell, which isn't the same as off
        ({}, None),
    ],
)
def test_reads_claudes_mic_button(windows, buttons, expected):
    class Button:
        def __init__(self, state):
            self.state = state

        def GetCurrentPropertyValue(self, _property):
            return self.state

    accessibility = windows._Accessibility()
    accessibility._buttons = lambda hwnd, names: [
        (name, windows._toggle_state(Button(state))) for name, state in buttons.items() if name in names
    ]
    assert accessibility.mic_is_on(APP, windows.MIC_BUTTON_PRESETS["claude"]) is expected
