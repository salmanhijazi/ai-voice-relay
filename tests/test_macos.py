"""macOS code. Most of this runs on any system; the last tests need a Mac, which CI doesn't use yet."""

import plistlib
import sys

import pytest

from voicerelay import autostart
from voicerelay.hotkey_field import key_token
from voicerelay.hotkeys import HotkeyManager, parse_hotkey
from voicerelay.macos.keys import KEY_CODES, KEY_NAMES, MODIFIER_FLAGS, modifiers_from_flags, parse_combo

on_mac = pytest.mark.skipif(sys.platform != "darwin", reason="needs macOS")


@pytest.fixture
def as_mac(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")


def test_key_codes_are_unique_and_cover_letters_and_digits():
    assert len(KEY_NAMES) == len(KEY_CODES)
    assert set("abcdefghijklmnopqrstuvwxyz0123456789") <= set(KEY_CODES)


def test_parse_combo():
    assert parse_combo("<enter>") == (0, 0x24)
    assert parse_combo("<ctrl>+<shift>+D") == (MODIFIER_FLAGS["ctrl"] | MODIFIER_FLAGS["shift"], 0x02)


@pytest.mark.parametrize("combo", ["", "<cmd>+", "<nope>+d", "<ctrl>+<nokey>", "<mouse5>"])
def test_parse_combo_rejects_what_it_cannot_type(combo):
    with pytest.raises(ValueError):
        parse_combo(combo)


def test_modifiers_from_flags():
    assert modifiers_from_flags(MODIFIER_FLAGS["cmd"] | MODIFIER_FLAGS["alt"] | 0x100) == {"cmd", "alt"}


def test_hotkeys_compare_key_codes(as_mac):
    assert ("vk", KEY_CODES["1"]) in parse_hotkey("<ctrl>+<alt>+1")


def test_hotkey_fires_once_per_press_and_is_hidden_from_other_apps(as_mac):
    fired = []
    manager = HotkeyManager()
    manager.add("<ctrl>+<alt>+1", lambda: fired.append(1))
    code, held = KEY_CODES["1"], {"ctrl", "alt"}

    assert manager.on_mac_event("key", code, True, {"ctrl"}) is False  # Option isn't held
    assert manager.on_mac_event("key", code, False, {"ctrl"}) is False
    assert manager.on_mac_event("key", code, True, held) is True
    assert manager.on_mac_event("key", code, True, held) is True  # auto-repeat
    assert manager.on_mac_event("key", code, False, held) is True
    assert fired == [1]
    assert manager.on_mac_event("key", code, True, held) is True
    assert fired == [1, 1]


def test_mouse_hotkey_hides_press_and_release(as_mac):
    fired = []
    manager = HotkeyManager()
    manager.add("<cmd>+<mouse5>", lambda: fired.append(1))

    assert manager.on_mac_event("mouse", "mouse5", True, set()) is False
    assert manager.on_mac_event("mouse", "mouse5", False, set()) is False
    assert manager.on_mac_event("mouse", "mouse5", True, {"cmd"}) is True
    assert manager.on_mac_event("mouse", "mouse5", False, {"cmd"}) is True
    assert fired == [1]


def test_recorder_uses_the_key_code_when_option_changes_the_character(as_mac):
    assert key_token("exclamdown", KEY_CODES["1"] << 24 | ord("¡")) == "1"
    assert key_token("F9", KEY_CODES["f9"] << 24) == "<f9>"


def test_launch_agent_is_written_and_removed(tmp_path):
    path = tmp_path / "LaunchAgents" / "agent.plist"
    autostart.set_launch_agent(path, True)
    agent = plistlib.loads(path.read_bytes())
    assert agent["RunAtLoad"] is True
    assert agent["ProgramArguments"][0] == sys.executable
    autostart.set_launch_agent(path, False)
    autostart.set_launch_agent(path, False)  # already gone
    assert not path.exists()


@on_mac
def test_backend_lists_apps():
    from voicerelay.backends import get_backend

    assert isinstance(get_backend().list_apps(), list)


@on_mac
def test_system_calls_work():
    from voicerelay.macos.event_tap import EventTap
    from voicerelay.macos.system import has_accessibility

    assert has_accessibility() in (True, False)
    tap = EventTap(lambda *_: False)
    tap.start()
    tap.stop()


@on_mac
def test_key_codes_match_pynputs():
    from pynput import keyboard

    for name in ("enter", "space", "f1", "f13", "f20", "page_up", "left"):
        assert keyboard.Key[name].value.vk == KEY_CODES[name]


@on_mac
def test_only_one_copy_can_run(tmp_path):
    import subprocess

    from voicerelay.app import _acquire_lock_file

    path = tmp_path / "running.lock"
    assert _acquire_lock_file(path)
    script = (
        f"from pathlib import Path; from voicerelay.app import _acquire_lock_file as f; print(f(Path({str(path)!r})))"
    )
    assert subprocess.check_output([sys.executable, "-c", script], text=True).strip() == "False"
