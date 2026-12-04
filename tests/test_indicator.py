import pytest

from voicerelay import indicator
from voicerelay.engine import State, Status
from voicerelay.indicator import ListeningIndicator, render_label


def test_label_is_a_see_through_pill_that_scales():
    small = render_label("Listening in Claude", 1.0)
    big = render_label("Listening in Claude", 2.0)
    assert small.mode == "RGBA"
    assert small.height == 40
    assert big.height == 80
    assert abs(big.width - 2 * small.width) <= 2
    assert small.getpixel((0, 0))[3] == 0  # rounded corner: transparent
    assert small.getpixel((small.width // 2, small.height // 2))[3] > 200  # middle: solid


def test_timer_and_bars_make_it_wider():
    plain = render_label("Listening in Claude")
    assert render_label("Listening in Claude", 1.0, 5.0).width > plain.width
    assert (
        render_label("Listening in Claude", 1.0, 5.0, [0.5]).width > render_label("Listening in Claude", 1.0, 5.0).width
    )


def test_longer_app_names_make_a_wider_label():
    assert render_label("Listening in ChatGPT Desktop").width > render_label("Listening in Codex").width


class FakeWindow:
    def __init__(self):
        self.calls = []
        self.images = []

    def show(self, render):
        self.images.append(render(1.0))
        self.calls.append("show")

    def hide(self):
        self.calls.append("hide")

    def destroy(self):
        self.calls.append("destroy")


class FakeMeter:
    def __init__(self, peaks=()):
        self.peaks = list(peaks)

    def peak(self):
        return self.peaks.pop(0) if self.peaks else None

    def reset(self):
        pass


class FakeSchedule:
    def __init__(self):
        self.pending = []

    def __call__(self, ms, fn):
        self.pending.append(fn)

    def run(self):
        pending, self.pending = self.pending, []
        for fn in pending:
            fn()


@pytest.fixture
def window(monkeypatch):
    fake = FakeWindow()
    monkeypatch.setattr(indicator, "is_supported", lambda: True)
    monkeypatch.setattr(indicator, "_new_window", lambda: fake)
    return fake


RECORDING = Status(State.RECORDING, "Claude", since=0.0)


def test_shows_while_recording_and_hides_after(window):
    shown = ListeningIndicator(meter=FakeMeter())
    shown.update(Status(State.READY), enabled=True)
    assert window.calls == []  # not even created until needed
    shown.update(RECORDING, enabled=True)
    shown.update(Status(State.READY), enabled=True)
    shown.close()
    assert window.calls == ["show", "hide", "destroy"]


def test_setting_off_hides_it(window):
    shown = ListeningIndicator(meter=FakeMeter())
    shown.update(RECORDING, enabled=True)
    shown.update(RECORDING, enabled=False)
    assert window.calls[-1] == "hide"


def test_ticks_while_shown_and_stops_after(window):
    schedule = FakeSchedule()
    shown = ListeningIndicator(schedule=schedule, meter=FakeMeter([0.0, 0.2, 0.5]))
    shown.update(RECORDING, enabled=True)
    schedule.run()
    schedule.run()
    assert window.calls == ["show"] * 3
    assert window.images[-1].width > window.images[0].width - 2  # timer and bars drawn throughout
    shown.update(Status(State.READY), enabled=True)
    schedule.run()  # the last tick notices and stops
    assert schedule.pending == []


def test_no_bars_when_the_mic_level_cant_be_read(window):
    shown = ListeningIndicator(meter=FakeMeter())
    shown.update(RECORDING, enabled=True)
    with_bars = render_label("Listening in Claude", 1.0, 0.0, [0.0])
    assert window.images[0].width < with_bars.width


def test_elapsed_time_format():
    assert indicator.format_elapsed(0) == "0:00"
    assert indicator.format_elapsed(65.9) == "1:05"
    assert indicator.format_elapsed(3725) == "1:02:05"


def test_a_failing_window_is_logged_and_given_up(monkeypatch):
    monkeypatch.setattr(indicator, "is_supported", lambda: True)

    def broken():
        raise OSError("no window for you")

    monkeypatch.setattr(indicator, "_new_window", broken)
    shown = ListeningIndicator(meter=FakeMeter())
    shown.update(RECORDING, enabled=True)  # doesn't raise
    shown.update(RECORDING, enabled=True)
    assert shown._failed
