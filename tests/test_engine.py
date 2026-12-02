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

    def press(self, platform, keys, step_delay):
        if self.fail:
            raise ControlError(f"{platform.name} isn't open")
        self.presses.append((platform.name, keys))
        if platform.name in self.mic and keys and keys[0] == platform.mic_keys:
            self.mic[platform.name] = not self.mic[platform.name]
        return {}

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


def test_cancel_stops_without_sending(engine, backend):
    run(engine, lambda: engine.toggle("Claude"), engine.cancel)
    assert backend.presses[-1] == ("Claude", ["<ctrl>+d"])
    assert engine.status().state is State.READY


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


def test_test_reports_back(engine):
    results = []
    run(engine, lambda: engine.test(engine.settings.platforms[0], lambda ok, msg: results.append((ok, msg))))
    assert results == [(True, "Found Claude")]
