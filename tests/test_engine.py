import pytest

from voicerelay.backends import ControlError
from voicerelay.config import Platform, Settings
from voicerelay.engine import Engine, State


class FakeBackend:
    """Records key presses instead of sending them."""

    def __init__(self) -> None:
        self.presses: list[tuple[str, list[str]]] = []
        self.fail = False
        self.mic: dict[str, bool] = {}  # app's real mic state; apps not listed are unknown
        self.front = "previous window"  # the app in front

    def press(self, platform, keys, step_delay, clear=False):
        if self.fail:
            raise ControlError(f"{platform.name} isn't open")
        self.presses.append((platform.name, [*keys, "clear"] if clear else keys))
        if platform.name in self.mic and keys and keys[0] == platform.mic_keys:
            self.mic[platform.name] = not self.mic[platform.name]
        return {}

    def show(self, platform):
        if self.fail:
            raise ControlError(f"{platform.name} isn't open")
        self.presses.append((platform.name, ["show"]))
        self.front = platform.name
        return "note"

    def is_in_front(self, platform):
        return self.front == platform.name

    def hide(self, platform, shown):
        assert shown == "note"
        self.presses.append((platform.name, ["hide"]))
        self.front = "previous window"

    def is_recording(self, platform):
        return self.mic.get(platform.name)

    def test(self, platform):
        return f"Found {platform.name}"

    def warm(self, platform):
        pass

    def list_apps(self):
        return []


@pytest.fixture
def backend():
    return FakeBackend()


@pytest.fixture
def notices():
    return []


@pytest.fixture
def engine(backend, notices):
    settings = Settings(sounds=False, cancel_hotkey="")
    settings.platforms = [
        Platform(name="Claude", process_name="claude", hotkey="<ctrl>+<alt>+1", mic_keys="<ctrl>+d"),
        Platform(
            name="Codex", process_name="codex", hotkey="<ctrl>+<alt>+2", mic_keys="<ctrl>+m", submit_key="ctrl+enter"
        ),
    ]
    return Engine(settings, backend=backend, on_notice=lambda title, message: notices.append(message))


def run(engine: Engine, *actions):
    for action in actions:
        action()
        engine.run_pending()


def test_first_press_starts_second_press_sends(engine, backend):
    run(engine, lambda: engine.toggle("Claude"))
    assert engine.status().state is State.RECORDING
    run(engine, lambda: engine.toggle("Claude"))
    assert engine.status().state is State.READY
    assert backend.presses == [
        ("Claude", ["<ctrl>+d"]),
        ("Claude", ["<ctrl>+d", "<enter>"]),
    ]


def test_uses_the_platforms_send_key(engine, backend):
    run(engine, lambda: engine.toggle("Codex"), lambda: engine.toggle("Codex"))
    assert backend.presses[-1] == ("Codex", ["<ctrl>+m", "<ctrl>+<enter>"])


def test_dont_send_only_stops_the_mic(engine, backend):
    engine.settings.platforms[0].submit_key = "none"
    run(engine, lambda: engine.toggle("Claude"), lambda: engine.toggle("Claude"))
    assert backend.presses[-1] == ("Claude", ["<ctrl>+d"])


def test_switching_apps_stops_the_first_without_sending(engine, backend):
    run(engine, lambda: engine.toggle("Claude"), lambda: engine.toggle("Codex"))
    assert backend.presses == [
        ("Claude", ["<ctrl>+d"]),
        ("Claude", ["<ctrl>+d"]),
        ("Codex", ["<ctrl>+m"]),
    ]
    assert engine.status().target == "Codex"


def test_cancel_stops_without_sending_and_clears_the_text(engine, backend):
    run(engine, lambda: engine.toggle("Claude"), engine.cancel)
    assert backend.presses[-1] == ("Claude", ["<ctrl>+d", "clear"])
    assert engine.status().state is State.READY


def test_switching_apps_stops_the_other_without_clearing_it(engine, backend):
    run(engine, lambda: engine.toggle("Claude"), lambda: engine.toggle("Codex"))
    assert ("Claude", ["<ctrl>+d"]) in backend.presses
    assert all("clear" not in keys for _, keys in backend.presses)


def test_app_not_open_is_reported_and_state_stays_ready(engine, backend, notices):
    backend.fail = True
    run(engine, lambda: engine.toggle("Claude"))
    assert engine.status().state is State.READY
    assert notices == ["Claude isn't open"]


def test_paused_ignores_hotkeys(engine, backend):
    run(engine, lambda: engine.set_paused(True), lambda: engine.toggle("Claude"))
    assert backend.presses == []
    assert engine.status().state is State.PAUSED


def test_pausing_stops_dictation(engine, backend):
    run(engine, lambda: engine.toggle("Claude"), lambda: engine.set_paused(True))
    assert backend.presses[-1] == ("Claude", ["<ctrl>+d"])


def test_disabled_platform_is_ignored(engine, backend):
    engine.settings.platforms[1].enabled = False
    run(engine, lambda: engine.toggle("Codex"))
    assert backend.presses == []


def test_mic_started_in_the_app_is_stopped_and_sent(engine, backend):
    backend.mic["Claude"] = True  # the user pressed Ctrl+D in Claude themselves
    run(engine, lambda: engine.toggle("Claude"))
    assert backend.presses == [("Claude", ["<ctrl>+d", "<enter>"])]
    assert engine.status().state is State.READY


def test_mic_stopped_in_the_app_makes_the_next_press_start(engine, backend):
    backend.mic["Claude"] = False
    run(engine, lambda: engine.toggle("Claude"))
    backend.mic["Claude"] = False  # the user stopped it in Claude
    run(engine, lambda: engine.toggle("Claude"))
    assert backend.presses == [("Claude", ["<ctrl>+d"]), ("Claude", ["<ctrl>+d"])]
    assert engine.status().state is State.RECORDING


def test_started_in_one_app_while_another_is_ours(engine, backend):
    backend.mic["Claude"] = True
    run(engine, lambda: engine.toggle("Codex"), lambda: engine.toggle("Claude"))
    assert backend.presses == [
        ("Codex", ["<ctrl>+m"]),
        ("Codex", ["<ctrl>+m"]),  # stopped without sending
        ("Claude", ["<ctrl>+d", "<enter>"]),
    ]
    assert engine.status().state is State.READY


def test_sync_shows_ready_once_the_app_stopped(engine, backend):
    backend.mic["Claude"] = False
    run(engine, lambda: engine.toggle("Claude"))
    engine._last_press = 0.0  # pretend the settle time has passed
    backend.mic["Claude"] = False
    engine.sync_with_app()
    assert engine.status().state is State.RECORDING  # one reading isn't enough
    engine.sync_with_app()
    assert engine.status().state is State.READY


def test_sync_keeps_recording_while_the_mic_is_on(engine, backend):
    backend.mic["Claude"] = False
    run(engine, lambda: engine.toggle("Claude"))
    engine._last_press = 0.0
    for _ in range(3):
        engine.sync_with_app()
    assert engine.status().state is State.RECORDING


def test_sync_notices_dictation_started_in_the_app(engine, backend):
    backend.mic["Claude"] = False
    engine.sync_with_app()
    assert engine.status().state is State.READY
    backend.mic["Claude"] = True  # the user started dictation in Claude itself
    engine.sync_with_app()
    assert engine.status().state is State.RECORDING
    assert engine.status().target == "Claude"
    assert backend.presses == []
    run(engine, lambda: engine.toggle("Claude"))  # the hotkey then stops and sends it
    assert backend.presses == [("Claude", ["<ctrl>+d", "<enter>"])]


def test_sync_waits_for_the_app_after_a_press(engine, backend):
    backend.mic["Claude"] = False
    run(engine, lambda: engine.toggle("Claude"), lambda: engine.toggle("Claude"))
    assert backend.presses[-1] == ("Claude", ["<ctrl>+d", "<enter>"])
    backend.mic["Claude"] = True  # the app hasn't caught up with the stop yet
    engine.sync_with_app()
    assert engine.status().state is State.READY


def test_sync_ignores_paused_and_disabled(engine, backend):
    backend.mic["Codex"] = True
    engine.settings.platforms[1].enabled = False
    engine.sync_with_app()
    assert engine.status().state is State.READY
    backend.mic["Claude"] = True
    run(engine, lambda: engine.set_paused(True))
    engine.sync_with_app()
    assert engine.status().state is State.PAUSED


def test_test_reports_back(engine):
    results = []
    run(engine, lambda: engine.test(engine.settings.platforms[0], lambda ok, msg: results.append((ok, msg))))
    assert results == [(True, "Found Claude")]


def test_show_hotkey_brings_the_app_forward_and_back(engine, backend):
    run(engine, lambda: engine.toggle_shown("Claude"))
    assert backend.front == "Claude"
    run(engine, lambda: engine.toggle_shown("Claude"))
    assert backend.presses == [("Claude", ["show"]), ("Claude", ["hide"])]
    assert engine.status().state is State.READY  # showing doesn't dictate


def test_dictating_while_shown_keeps_the_app_in_front(engine, backend):
    run(engine, lambda: engine.toggle_shown("Claude"), lambda: engine.toggle("Claude"))
    assert backend.front == "Claude"
    run(engine, lambda: engine.toggle_shown("Claude"))  # still goes back to where you were
    assert backend.presses == [("Claude", ["show"]), ("Claude", ["<ctrl>+d"]), ("Claude", ["hide"])]


def test_show_hotkey_does_nothing_when_you_are_already_in_the_app(engine, backend):
    backend.front = "Claude"  # the user switched to Claude themselves
    run(engine, lambda: engine.toggle_shown("Claude"))
    assert backend.presses == []


def test_show_hotkey_after_switching_away_shows_the_app_again(engine, backend):
    run(engine, lambda: engine.toggle_shown("Claude"))
    backend.front = "Notepad"  # the user clicked another window
    run(engine, lambda: engine.toggle_shown("Claude"))
    assert backend.presses == [("Claude", ["show"]), ("Claude", ["show"])]


def test_show_hotkey_for_an_app_that_isnt_open_is_reported(engine, backend, notices):
    backend.fail = True
    run(engine, lambda: engine.toggle_shown("Claude"))
    assert notices == ["Claude isn't open"]


def test_status_says_when_dictation_started(engine, backend):
    assert engine.status().since is None
    run(engine, lambda: engine.toggle("Claude"))
    started = engine.status().since
    assert started is not None
    run(engine, lambda: engine.toggle("Codex"))  # switching apps starts a new count
    assert engine.status().since >= started
    run(engine, lambda: engine.toggle("Codex"))
    assert engine.status().since is None


def test_hotkeys_dont_act_while_paused_or_while_settings_records_one(engine):
    assert engine._listening()
    run(engine, lambda: engine.set_paused(True))
    assert not engine._listening()  # so a mouse button or media key hotkey keeps its usual job
    run(engine, lambda: engine.set_paused(False))
    engine.set_hotkeys_suspended(True)
    assert not engine._listening()


def test_stop_drops_queued_presses(engine, backend):
    engine.toggle("Claude")
    engine.toggle("Codex")
    engine.stop()
    engine.run_pending()
    assert backend.presses == []
