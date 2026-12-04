from voicerelay.mic_level import LevelScale, MicMeter


def bars(peaks):
    scale = LevelScale()
    return [scale(p) for p in peaks]


def test_room_noise_stays_flat():
    assert max(bars([0.005, 0.008, 0.006, 0.01, 0.007] * 20)) < 0.2


def test_soft_and_loud_voices_both_move_the_bars():
    quiet = [0.006] * 15
    soft = bars(quiet + [0.02, 0.04, 0.015, 0.03] * 10)[15:]
    loud = bars(quiet + [0.2, 0.4, 0.15, 0.3] * 10)[15:]
    assert sum(soft) / len(soft) > 0.15  # just above a whisper: visible, if small
    assert sum(loud) / len(loud) > 0.6


def test_a_long_whisper_stays_small():
    whisper = bars([0.001] * 15 + [0.007, 0.012, 0.02, 0.03, 0.015] * 90)  # 30 s, on a quiet mic
    first, last = whisper[15:90], whisper[-75:]
    assert sum(last) / len(last) < 0.2
    assert sum(last) / len(last) <= sum(first) / len(first) + 0.02  # doesn't grow the longer you whisper


def test_breathing_after_speech_stays_low():
    levels = bars([0.006] * 30 + [0.2] * 20 + [0.006, 0.015, 0.02, 0.012, 0.008] * 40)
    assert max(levels[95:]) < 0.25


def test_pauses_between_words_drop_back_down():
    levels = bars([0.006] * 15 + [0.2] * 10 + [0.006] * 3)
    assert levels[24] > 0.8
    assert levels[-1] < 0.1


def test_silence_reads_as_zero():
    assert bars([0.0, 0.0, 0.0]) == [0.0, 0.0, 0.0]


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def test_a_missing_mic_is_retried_now_and_then(monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr("voicerelay.mic_level.time.monotonic", clock)
    opened = []

    class Meter:
        def GetPeakValue(self):
            return 0.25

    def open_meter():
        opened.append(clock.now)
        if len(opened) == 1:
            raise OSError("no recording device")
        return Meter()

    meter = MicMeter(open_meter)
    assert meter.peak() is None
    clock.now += 1
    assert meter.peak() is None  # too soon to try again
    assert opened == [100.0]
    clock.now += 10
    assert meter.peak() == 0.25
    assert meter.peak() == 0.25  # opened once, then reused
    assert len(opened) == 2
