"""Entry point: the tray application, plus a small command-line interface.

Threads at runtime:
    * main thread: Tk event loop (Settings window, dialogs)
    * pystray thread: the tray icon and its menu (macOS: on the main thread)
    * input hook threads: hotkeys
    * engine worker: presses keys in target apps

Tk is not thread-safe, so other threads hand UI work to the main thread through
:meth:`App.call_in_ui`.
"""

from __future__ import annotations

import argparse
import logging
import os
import queue
import subprocess
import sys
import tkinter as tk
from collections.abc import Callable
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import TracebackType
from typing import IO

from voicerelay import __version__
from voicerelay.config import Platform, Settings, config_dir, config_path, load_settings, log_path, save_settings
from voicerelay.engine import Engine, Status, TestCallback
from voicerelay.icons import apply_window_icon, set_app_identity
from voicerelay.indicator import ListeningIndicator
from voicerelay.settings_ui import SettingsWindow
from voicerelay.tray import Tray

log = logging.getLogger("voicerelay")

_UI_POLL_MS = 50
_SINGLE_INSTANCE_MUTEX = "AIVoiceRelay.SingleInstance"
_lock_file: IO[str] | None = None  # macOS/Linux: kept open while running


class App:
    def __init__(self) -> None:
        self.settings = load_settings()
        self._ui_queue: queue.Queue[Callable[[], None]] = queue.Queue()
        self._settings_window: SettingsWindow | None = None

        set_app_identity()
        self.root = tk.Tk()
        self.root.withdraw()  # no main window; only the tray icon and the Settings window
        apply_window_icon(self.root)
        if sys.platform == "darwin":
            from voicerelay.macos.system import has_accessibility, hide_dock_icon

            hide_dock_icon()
            has_accessibility(ask=True)
        # With the windowed launcher there's no console, so Tk's default error printout is lost.
        self.root.report_callback_exception = self._on_tk_error

        self.engine = Engine(
            self.settings,
            on_status=lambda status: self.call_in_ui(lambda: self._show_status(status)),
            on_notice=lambda title, message: self.tray.notify(title, message),
        )
        self.tray = Tray(self)
        self.indicator = ListeningIndicator(schedule=self.root.after)

    def run(self) -> None:
        log.info("AI Voice Relay %s starting. Config: %s", __version__, config_path())
        for platform in self.settings.platforms:
            if platform.enabled:
                log.info("  %s: %s toggles dictation", platform.name, platform.hotkey)
        self.tray.start()
        self.engine.start()
        self.root.after(_UI_POLL_MS, self._process_ui_queue)
        self.root.mainloop()

    def call_in_ui(self, fn: Callable[[], None]) -> None:
        """Run ``fn`` on the Tk thread. Safe to call from any thread."""
        self._ui_queue.put(fn)

    def _process_ui_queue(self) -> None:
        while True:
            try:
                fn = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:
                log.exception("UI callback failed")
        self.root.after(_UI_POLL_MS, self._process_ui_queue)

    def _show_status(self, status: Status) -> None:
        self.tray.update(status)
        self.indicator.update(status, self.settings.listening_indicator)

    def _on_tk_error(self, exc_type: type[BaseException], exc: BaseException, tb: TracebackType | None) -> None:
        log.error("Error in the Settings window", exc_info=(exc_type, exc, tb))
        self.tray.notify("AI Voice Relay error", f"{exc_type.__name__}: {exc}. Details are in the log.")

    # ------------------------------------------------------------------ tray menu actions

    def toggle_pause(self) -> None:
        self.engine.set_paused(not self.engine.paused)

    def open_settings(self) -> None:
        if self._settings_window is not None and self._settings_window.win.winfo_exists():
            self._settings_window.win.lift()
            self._settings_window.win.focus_force()
            return
        # Pressing a hotkey while recording it in Settings must not start dictation.
        self.engine.set_hotkeys_suspended(True)
        self._settings_window = SettingsWindow(
            self.root,
            self.settings,
            on_save=self._save_settings,
            list_apps=self.engine.list_apps,
            on_test=self._run_test,
            on_close=lambda: self.engine.set_hotkeys_suspended(False),
        )

    def open_log(self) -> None:
        _open_path(log_path())

    def quit(self) -> None:
        log.info("Quitting")
        self.engine.stop()
        try:
            self.indicator.close()
        except Exception:
            log.exception("Could not close the listening label")  # quit anyway
        self.tray.stop()
        self.root.quit()

    def _save_settings(self, settings: Settings) -> None:
        self.settings = settings
        save_settings(settings)
        self.engine.apply_settings(settings)
        self.indicator.update(self.engine.status(), settings.listening_indicator)

    def _run_test(self, platform: Platform, on_result: TestCallback) -> None:
        # The engine reports from its worker thread; hop back to Tk before touching widgets.
        self.engine.test(platform, lambda ok, message: self.call_in_ui(lambda: on_result(ok, message)))


# ---------------------------------------------------------------------- process setup


def _setup_logging(verbose: bool) -> None:
    config_dir().mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)

    file_handler = RotatingFileHandler(log_path(), maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)
    if sys.stderr is not None:  # None when started without a console (ai-voice-relayw)
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(formatter)
        root.addHandler(console_handler)
    for noisy in ("PIL", "comtypes"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _enable_dpi_awareness() -> None:
    """Render crisply on scaled displays, and keep window coordinates in real pixels."""
    if sys.platform == "win32":
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
        except (AttributeError, OSError):
            pass  # older Windows, or already set


def _acquire_single_instance() -> bool:
    """False if AI Voice Relay is already running (two instances would both react to hotkeys)."""
    if sys.platform != "win32":
        return _acquire_lock_file(config_dir() / "running.lock")
    import ctypes

    error_already_exists = 183
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    # The mutex lives as long as the process; Windows releases it on exit.
    kernel32.CreateMutexW(None, False, _SINGLE_INSTANCE_MUTEX)
    return ctypes.get_last_error() != error_already_exists


def _acquire_lock_file(path: Path) -> bool:
    """Lock a file for as long as the process lives. The system releases it on exit."""
    import fcntl

    global _lock_file
    _lock_file = path.open("w")
    try:
        fcntl.flock(_lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _open_path(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.run(["open", str(path)], check=False)
    else:
        subprocess.run(["xdg-open", str(path)], check=False)


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="ai-voice-relay",
        description="Global hotkeys that start, stop and send dictation in Claude, Codex and other desktop apps.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--verbose", action="store_true", help="log debug details")
    parser.add_argument("--list-apps", action="store_true", help="list running apps that have a window, then exit")
    args = parser.parse_args()

    _setup_logging(args.verbose)
    if args.list_apps:
        from voicerelay.backends import get_backend

        for process_name, title in get_backend().list_apps():
            print(f"{process_name:<28} {title}")
        return

    if not _acquire_single_instance():
        log.info("AI Voice Relay is already running; look for its icon in the system tray")
        return
    _enable_dpi_awareness()
    App().run()


if __name__ == "__main__":
    main()
