"""The core of AI Voice Relay: turn hotkey presses into dictation start/stop/send.

Press a platform's hotkey once, and AI Voice Relay brings that app forward, presses
the app's own mic shortcut and switches you back. Press it again, and it presses
the mic shortcut to stop, then the send key, and switches you back.

Following the app:
    For apps whose mic state the backend can read (see ``MIC_BUTTON_PRESETS``),
    each press acts on the app's real state rather than on what AI Voice Relay
    last pressed: if you started dictation in the app yourself, the hotkey stops
    and sends it. The apps are also checked every second or two (every second
    while dictating), so the status (tray icon, listening label) follows the
    app's real mic: starting or stopping it inside the app shows up within
    about two seconds.

Showing an app:
    A platform's ``show_hotkey`` brings the app to the front and leaves it there,
    e.g. to pick a chat with the app's own shortcuts. Pressed again, it switches
    back to the window you were in. While the app is in front, for whatever
    reason, the dictation hotkey works in place: no window switching at all.

Threading model:
    Hotkey callbacks run on the operating system's keyboard hook. Windows
    silently removes hooks that take too long, so those callbacks only put work
    on a queue. A single worker thread runs the queue in order, so two quick
    presses can never interleave their keystrokes.
"""

from __future__ import annotations

import copy
import logging
import queue
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any

from voicerelay import sounds
from voicerelay.backends import Backend, ControlError, get_backend
from voicerelay.config import SUBMIT_COMBOS, Platform, Settings
from voicerelay.hotkeys import HotkeyManager
from voicerelay.sounds import Cue

log = logging.getLogger(__name__)

_SYNC_INTERVAL = 1.0  # seconds between checks of the app's mic while dictating
_IDLE_SYNC_INTERVAL = 2.0  # seconds between checks of the apps' mics otherwise
_STOP_TIMEOUT = 5.0  # seconds to wait for a press in progress when quitting
_SYNC_SETTLE = 1.5  # seconds after a key press before trusting the app's mic state
_SYNC_OFF_READINGS = 2  # consecutive "mic off" readings before the status goes back to ready


class State(Enum):
    READY = "ready"
    RECORDING = "recording"
    PAUSED = "paused"


@dataclass(frozen=True)
class Status:
    state: State
    target: str = ""  # platform name while recording
    since: float | None = None  # time.monotonic() when recording started

    def describe(self) -> str:
        if self.state is State.RECORDING:
            return f"Dictating into {self.target}"
        return "Paused" if self.state is State.PAUSED else "Ready"


StatusCallback = Callable[[Status], None]
NoticeCallback = Callable[[str, str], None]  # (title, message)
TestCallback = Callable[[bool, str], None]  # (ok, message)


class Engine:
    """Tracks which app is dictating and drives the backend from a worker thread.

    Public methods are safe to call from any thread: they only enqueue work.
    """

    def __init__(
        self,
        settings: Settings,
        on_status: StatusCallback = lambda status: None,
        on_notice: NoticeCallback = lambda title, message: None,
        backend: Backend | None = None,
    ) -> None:
        self.settings = copy.deepcopy(settings)
        self._on_status = on_status
        self._on_notice = on_notice
        self._backend = backend or get_backend()
        self._queue: queue.Queue[tuple[Callable[..., None], tuple[Any, ...]] | None] = queue.Queue()
        self._hotkeys: HotkeyManager | None = None
        self._recording: str | None = None  # name of the platform that is dictating
        self._recording_since: float | None = None  # time.monotonic() when it started
        self._paused = False
        self._hotkeys_suspended = False
        self._pressed_at: float | None = None  # when the last hotkey fired, for latency logging
        self._last_press = 0.0  # monotonic time keys were last sent to an app
        self._off_readings = 0  # consecutive checks that found the app's mic off
        self._shown: tuple[str, Any] | None = None  # (platform name, backend's note) of the app we brought forward
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------ public API

    def start(self) -> None:
        """Start the worker thread and register the hotkeys."""
        self._thread = threading.Thread(target=self._worker, name="voicerelay-engine", daemon=True)
        self._thread.start()
        self._submit(self._apply, self.settings)

    def stop(self) -> None:
        """Stop the hotkeys, drop queued presses, and wait for one in progress to finish.

        Waiting matters: a press in progress may have made the app see-through, and puts
        it back as it finishes.
        """
        if self._hotkeys:
            self._hotkeys.stop()
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        self._queue.put(None)
        if self._thread is not None:
            self._thread.join(timeout=_STOP_TIMEOUT)

    def apply_settings(self, settings: Settings) -> None:
        self._submit(self._apply, copy.deepcopy(settings))

    def toggle(self, platform_name: str) -> None:
        """Start dictating into the platform, or stop and send if it already is."""
        self._pressed_at = time.perf_counter()
        self._submit(self._toggle, platform_name)

    def toggle_shown(self, platform_name: str) -> None:
        """Bring the app to the front, or if it's in front because of this, switch back."""
        self._submit(self._toggle_shown, platform_name)

    def cancel(self) -> None:
        """Stop dictating without sending, and empty the app's text box."""
        self._submit(self._stop_current, False, True)

    def test(self, platform: Platform, on_result: TestCallback) -> None:
        """Bring the app forward and focus its text box (no keys pressed), then report."""
        self._submit(self._test, copy.deepcopy(platform), on_result)

    def set_paused(self, paused: bool) -> None:
        self._submit(self._set_paused, paused)

    def set_hotkeys_suspended(self, suspended: bool) -> None:
        """Ignore hotkeys, e.g. while the Settings window is recording a new one."""
        self._hotkeys_suspended = suspended

    def list_apps(self) -> list[tuple[str, str]]:
        return self._backend.list_apps()

    @property
    def paused(self) -> bool:
        return self._paused

    def status(self) -> Status:
        if self._paused:
            return Status(State.PAUSED)
        if self._recording:
            return Status(State.RECORDING, self._recording, self._recording_since)
        return Status(State.READY)

    def run_pending(self) -> None:
        """Run queued work on the calling thread. Used by tests instead of ``start``."""
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                return
            if item is not None:
                self._run(*item)

    # ------------------------------------------------------------------ worker

    def _submit(self, fn: Callable[..., None], *args: Any) -> None:
        self._queue.put((fn, args))

    def _worker(self) -> None:
        while True:
            try:
                item = self._queue.get(timeout=_SYNC_INTERVAL if self._recording else _IDLE_SYNC_INTERVAL)
            except queue.Empty:
                self.sync_with_app()
                continue
            if item is None:
                return
            self._run(*item)

    def sync_with_app(self) -> None:
        """Follow the apps' real mics: notice dictation started or stopped inside an app.

        Runs on the worker thread every second or two; public for tests.
        """
        if self._paused or time.monotonic() - self._last_press < _SYNC_SETTLE:
            return
        name = self._recording
        if not name:
            for platform in self.settings.platforms:
                if platform.enabled and self._app_mic_on(platform):
                    log.info("Dictation in %s was started in the app", platform.name)
                    self._set_recording(platform.name)
                    self._off_readings = 0
                    self._emit_status()
                    return
            return
        platform = self.settings.find_platform(name)
        if platform is None or self._app_mic_on(platform) is not False:
            self._off_readings = 0
            return
        self._off_readings += 1
        if self._off_readings >= _SYNC_OFF_READINGS:
            log.info("Dictation in %s was stopped in the app", name)
            self._set_recording(None)
            self._emit_status()

    def _set_recording(self, name: str | None) -> None:
        if name != self._recording:
            self._recording_since = time.monotonic() if name else None
        self._recording = name

    def _app_mic_on(self, platform: Platform) -> bool | None:
        """The app's real mic state, or None if the backend can't tell."""
        try:
            return self._backend.is_recording(platform)
        except Exception:
            log.debug("Could not read the mic state of %s", platform.name, exc_info=True)
            return None

    def _run(self, fn: Callable[..., None], args: tuple[Any, ...]) -> None:
        try:
            fn(*args)
        except ControlError as exc:  # expected problems, e.g. the app isn't open
            log.warning("%s", exc)
            self._play(Cue.ERROR)
            self._on_notice("AI Voice Relay", str(exc))
        except Exception as exc:
            log.exception("Unexpected error in %s", fn.__name__)
            self._play(Cue.ERROR)
            self._on_notice("AI Voice Relay error", str(exc))
        self._emit_status()

    def _apply(self, settings: Settings) -> None:
        self.settings = settings
        if self._recording:
            platform = settings.find_platform(self._recording)
            if platform is None or not platform.enabled:
                self._set_recording(None)

        if self._hotkeys:
            self._hotkeys.stop()
        self._hotkeys = HotkeyManager()
        listening = self._listening
        for platform in settings.platforms:
            if not platform.enabled:
                continue
            name = platform.name
            if platform.hotkey:
                self._hotkeys.add(platform.hotkey, lambda name=name: self.toggle(name), when=listening)
            if platform.show_hotkey:
                self._hotkeys.add(platform.show_hotkey, lambda name=name: self.toggle_shown(name), when=listening)
        if settings.cancel_hotkey:
            # Only while dictating, so a mouse button as the cancel hotkey keeps its job otherwise.
            self._hotkeys.add(settings.cancel_hotkey, self.cancel, when=lambda: listening() and bool(self._recording))
        self._hotkeys.start()

        # Do slow one-time lookups now, so the first hotkey press is as fast as later ones.
        for platform in settings.platforms:
            if platform.enabled:
                try:
                    self._backend.warm(platform)
                except Exception:
                    log.debug("Warm-up failed for %s", platform.name, exc_info=True)

    def _listening(self) -> bool:
        """Whether hotkeys act. If not, they're left alone: buttons and media keys keep their jobs.

        Called on the input hook's thread.
        """
        return not self._paused and not self._hotkeys_suspended

    # -------------------------------------------------------------- showing an app

    def _toggle_shown(self, name: str) -> None:
        platform = self.settings.find_platform(name)
        if self._paused or platform is None or not platform.enabled:
            return
        shown = self._shown if self._shown and self._shown[0] == name else None
        if self._backend.is_in_front(platform):
            if shown is None:
                log.info("%s is already in front", name)  # e.g. the user switched to it: nothing to go back to
                return
            self._shown = None
            self._backend.hide(platform, shown[1])
            log.info("Switched back from %s", name)
            return
        # Not shown, or the user has since moved to another window: show it from where they are now.
        self._shown = (name, self._backend.show(platform))
        log.info("Showing %s", name)

    def _toggle(self, name: str) -> None:
        if self._paused:
            return
        platform = self.settings.find_platform(name)
        if platform is None or not platform.enabled:
            return
        mic_on = self._app_mic_on(platform)
        if mic_on is None:  # can't tell: trust what we last pressed
            mic_on = self._recording == name
        elif mic_on != (self._recording == name):
            log.info("%s's mic is %s in the app; following the app", name, "on" if mic_on else "off")
            if self._recording == name:
                self._set_recording(None)  # stopped in the app: this press starts again

        if mic_on:
            if self._recording != name:  # started in the app, while another app may be ours
                self._stop_current(send=False)
            self._stop(platform, send=True)
            return
        # Only one app dictates at a time: stop the other one (without sending) first.
        self._stop_current(send=False)
        self._press(platform, [platform.mic_keys])
        self._set_recording(name)
        self._off_readings = 0
        log.info("Dictation started in %s", name)
        self._play(Cue.START)

    def _stop_current(self, send: bool, clear: bool = False) -> None:
        if not self._recording:
            return
        platform = self.settings.find_platform(self._recording)
        if platform is None:
            self._set_recording(None)
        else:
            self._stop(platform, send, clear)

    def _stop(self, platform: Platform, send: bool, clear: bool = False) -> None:
        keys = [platform.mic_keys]
        submit = SUBMIT_COMBOS.get(platform.submit_key) if send else None
        if submit:
            keys.append(submit)
        # Clear the state first: even if pressing fails, the app is no longer "ours".
        self._set_recording(None)
        self._press(platform, keys, clear)
        log.info("Dictation %s in %s", "sent" if send else "cancelled" if clear else "stopped", platform.name)
        self._play(Cue.SEND if send else Cue.CANCEL)

    def _set_paused(self, paused: bool) -> None:
        if paused:
            self._stop_current(send=False)
        self._paused = paused

    def _test(self, platform: Platform, on_result: TestCallback) -> None:
        try:
            on_result(True, self._backend.test(platform))
        except ControlError as exc:
            on_result(False, str(exc))

    def _press(self, platform: Platform, keys: list[str], clear: bool = False) -> None:
        started = time.perf_counter()
        self._last_press = time.monotonic()
        timings = self._backend.press(platform, keys, max(0, self.settings.step_delay_ms) / 1000, clear)
        if self._pressed_at is not None:
            queued = round((started - self._pressed_at) * 1000)
            self._pressed_at = None
            steps = ", ".join(f"{step} {ms}" for step, ms in timings.items())
            log.info("%s %s: queued %d ms; %s (ms)", platform.name, " then ".join(keys), queued, steps)

    def _play(self, cue: Cue) -> None:
        if self.settings.sounds:
            sounds.play(cue)

    def _emit_status(self) -> None:
        try:
            self._on_status(self.status())
        except Exception:
            log.exception("Status callback failed")
