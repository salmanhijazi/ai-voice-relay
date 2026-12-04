"""The Settings window: the list of platforms (target apps) and a few general options.

The window edits a private copy of the settings and only hands it back through
``on_save`` after validation, so the running engine never sees half-edited values.
"""

from __future__ import annotations

import copy
import logging
import tkinter as tk
from collections.abc import Callable
from tkinter import font as tkfont
from tkinter import messagebox, ttk

from voicerelay import autostart, indicator
from voicerelay.config import AFTER_LABELS, SUBMIT_KEYS, SUBMIT_LABELS, TEXT_BOX_PRESETS, Platform, Settings
from voicerelay.engine import TestCallback
from voicerelay.hotkey_field import HotkeyField, format_hotkey
from voicerelay.hotkeys import parse_hotkey

log = logging.getLogger(__name__)

PAGE_COLOR = "#f3f3f3"  # the window, around the cards
CARD_COLOR = "#ffffff"
BORDER_COLOR = "#e5e5e5"
SELECTED_COLOR = "#dcebfa"
HINT_COLOR = "#6b6b6b"
SUCCESS_COLOR = "#2e7d32"
ERROR_COLOR = "#c62828"
HINT_WRAP = 360


def _apply_style(window: tk.Misc) -> None:
    """A light, flat look in the style of Windows 11's settings, with the system's own controls."""
    families = set(tkfont.families(window))
    family = next((f for f in ("Segoe UI Variable Text", "Segoe UI") if f in families), None)
    if family:
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont"):
            tkfont.nametofont(name, window).configure(family=family, size=10)
    base = tkfont.nametofont("TkDefaultFont", window).actual()
    style = ttk.Style(window)
    # Widgets sit on white cards by default; the page around them is a light grey.
    for name in ("TFrame", "TLabel", "TCheckbutton"):
        style.configure(name, background=CARD_COLOR)
    style.configure("Page.TFrame", background=PAGE_COLOR)
    style.configure("Heading.TLabel", background=PAGE_COLOR, font=(base["family"], 11, "bold"))
    style.configure("Hint.TLabel", foreground=HINT_COLOR, font=(base["family"], 9))


def _invert(mapping: dict[str, str]) -> dict[str, str]:
    return {label: key for key, label in mapping.items()}


class SettingsWindow:
    def __init__(
        self,
        root: tk.Tk,
        settings: Settings,
        on_save: Callable[[Settings], None],
        list_apps: Callable[[], list[tuple[str, str]]],
        on_test: Callable[[Platform, TestCallback], None],
        on_close: Callable[[], None],
    ) -> None:
        """
        Args:
            on_save: receives the validated new settings.
            list_apps: running apps, for the App dropdown.
            on_test: runs the Test button's check and reports back on the Tk thread.
            on_close: called once the window is gone, whether saved or not.
        """
        self.data = copy.deepcopy(settings)
        self._original = settings.to_dict()
        self._on_save = on_save
        self._list_apps = list_apps
        self._on_test = on_test
        self._current: int | None = None  # index of the platform shown in the form

        self.win = tk.Toplevel(root, background=PAGE_COLOR)
        self.win.title("AI Voice Relay Settings")
        _apply_style(self.win)
        # <Destroy> fires for every child widget too; only react to the window itself.
        self.win.bind("<Destroy>", lambda event: on_close() if event.widget is self.win else None)
        self.win.protocol("WM_DELETE_WINDOW", self._close)

        # Packed first, at the bottom, so the buttons stay visible however small the window gets.
        buttons = ttk.Frame(self.win, padding=(20, 0, 20, 16), style="Page.TFrame")
        buttons.pack(side="bottom", fill="x")
        ttk.Button(buttons, text="Save", default="active", command=self._save).pack(side="right")
        ttk.Button(buttons, text="Cancel", command=self.win.destroy).pack(side="right", padx=8)

        body = ttk.Frame(self.win, padding=(20, 8, 20, 16), style="Page.TFrame")
        body.pack(side="top", fill="both", expand=True)
        self._build_platforms(body)
        self._build_general(body)

        self._refresh_list()
        if self.data.platforms:
            self._select(0)
        self._fit_and_show()

    # ------------------------------------------------------------------ layout

    def _fit_and_show(self) -> None:
        # Size to the content: a fixed pixel size is too small on scaled (high-DPI) displays.
        self.win.update_idletasks()
        width, height = self.win.winfo_reqwidth(), self.win.winfo_reqheight()
        self.win.minsize(width, height)
        self.win.geometry(f"{width + 40}x{height}")
        # Opened from the tray, a new window can appear behind others; pop it to the front once.
        self.win.attributes("-topmost", True)
        self.win.after(300, lambda: self.win.attributes("-topmost", False))
        self.win.lift()
        self.win.focus_force()

    @staticmethod
    def _card(parent: ttk.Frame, title: str, expand: bool = False) -> ttk.Frame:
        """A heading, then a white card with a thin border. Returns the card's inside."""
        ttk.Label(parent, text=title, style="Heading.TLabel").pack(anchor="w", pady=(8, 6))
        border = tk.Frame(parent, background=CARD_COLOR, highlightbackground=BORDER_COLOR, highlightthickness=1)
        border.pack(fill="both" if expand else "x", expand=expand)
        inside = ttk.Frame(border, padding=16)
        inside.pack(fill="both", expand=True)
        return inside

    def _build_platforms(self, parent: ttk.Frame) -> None:
        box = self._card(parent, "Platforms", expand=True)

        sidebar = ttk.Frame(box)
        sidebar.pack(side="left", fill="y")
        self.listbox = tk.Listbox(
            sidebar,
            width=18,
            height=10,
            exportselection=False,
            activestyle="none",
            relief="flat",
            borderwidth=0,
            highlightthickness=1,
            highlightbackground=BORDER_COLOR,
            highlightcolor=BORDER_COLOR,
            selectbackground=SELECTED_COLOR,
            selectforeground="black",
        )
        self.listbox.pack(fill="y", expand=True)
        self.listbox.bind("<<ListboxSelect>>", self._on_list_select)
        list_buttons = ttk.Frame(sidebar)
        list_buttons.pack(fill="x", pady=(8, 0))
        ttk.Button(list_buttons, text="Add", width=7, command=self._add).pack(side="left")
        ttk.Button(list_buttons, text="Remove", width=8, command=self._remove).pack(side="left", padx=(6, 0))

        form = ttk.Frame(box)
        form.pack(side="left", fill="both", expand=True, padx=(20, 0))
        form.columnconfigure(1, weight=1)
        # Plain fields, named after the Platform attributes they edit.
        self.fields: dict[str, tk.Variable] = {
            "name": tk.StringVar(),
            "enabled": tk.BooleanVar(),
            "process_name": tk.StringVar(),
            "hotkey": tk.StringVar(),
            "mic_keys": tk.StringVar(),
            "show_hotkey": tk.StringVar(),
        }
        # Dropdowns show friendly labels, mapped back to stored values in _commit.
        self.submit_label = tk.StringVar()
        self.after_label = tk.StringVar()

        app_picker = ttk.Frame(form)
        self.app_combo = ttk.Combobox(app_picker, textvariable=self.fields["process_name"])
        self.app_combo.pack(side="left", fill="x", expand=True)
        ttk.Button(app_picker, text="Refresh", command=self._refresh_apps).pack(side="left", padx=(4, 0))

        rows: list[tuple[str, tk.Widget, str]] = [
            ("Name", ttk.Entry(form, textvariable=self.fields["name"]), ""),
            ("", ttk.Checkbutton(form, text="Enabled", variable=self.fields["enabled"]), ""),
            ("App", app_picker, "Must be running to be listed."),
            (
                "Your hotkey",
                HotkeyField(form, self.fields["hotkey"], allow_mouse=True),
                "Press once to dictate, again to send.",
            ),
            (
                "App's mic shortcut",
                HotkeyField(form, self.fields["mic_keys"], require_modifier=False),
                "Claude's is Ctrl + D.",
            ),
            ("Send with", self._dropdown(form, self.submit_label, [SUBMIT_LABELS[k] for k in SUBMIT_KEYS]), ""),
            ("Afterwards", self._dropdown(form, self.after_label, list(AFTER_LABELS.values())), ""),
            (
                "Show / hide hotkey",
                HotkeyField(form, self.fields["show_hotkey"], allow_mouse=True),
                "Optional: brings the app forward, e.g. to pick a chat, and back.",
            ),
        ]
        row = 0
        for label, widget, hint in rows:
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", pady=(6, 0), padx=(0, 16))
            widget.grid(row=row, column=1, sticky="we", pady=(6, 0))
            row += 1
            if hint:
                ttk.Label(form, text=hint, style="Hint.TLabel", wraplength=HINT_WRAP).grid(
                    row=row, column=1, sticky="w", pady=(2, 0)
                )
                row += 1

        test = ttk.Frame(form)
        test.grid(row=row, column=1, sticky="we", pady=(16, 0))
        ttk.Button(test, text="Test", command=self._test).pack(side="left", anchor="n")
        self.test_result = ttk.Label(test, wraplength=HINT_WRAP - 80)
        self.test_result.pack(side="left", padx=(10, 0))
        self._show_test_hint()
        self._refresh_apps()

    @staticmethod
    def _dropdown(parent: tk.Misc, variable: tk.StringVar, values: list[str]) -> ttk.Combobox:
        return ttk.Combobox(parent, textvariable=variable, values=values, state="readonly", width=32)

    def _build_general(self, parent: ttk.Frame) -> None:
        box = self._card(parent, "General")
        self.cancel_hotkey = tk.StringVar(value=self.data.cancel_hotkey)
        self.sounds = tk.BooleanVar(value=self.data.sounds)
        self.listening_indicator = tk.BooleanVar(value=self.data.listening_indicator)
        self.step_delay = tk.IntVar(value=self.data.step_delay_ms)

        ttk.Label(box, text="Cancel hotkey").grid(row=0, column=0, sticky="w", padx=(0, 16))
        HotkeyField(box, self.cancel_hotkey, allow_mouse=True, width=20).grid(row=0, column=1, sticky="w")
        ttk.Label(box, text="Stops the mic and clears the text box.", style="Hint.TLabel").grid(
            row=0, column=2, sticky="w", padx=(12, 0)
        )
        ttk.Label(box, text="Step delay (ms)").grid(row=1, column=0, sticky="w", padx=(0, 16), pady=(8, 0))
        ttk.Spinbox(box, from_=0, to=1000, increment=10, textvariable=self.step_delay, width=8).grid(
            row=1, column=1, sticky="w", pady=(8, 0)
        )
        ttk.Label(box, text="Raise it if an app misses keys.", style="Hint.TLabel").grid(
            row=1, column=2, sticky="w", padx=(12, 0), pady=(8, 0)
        )
        # Not part of Settings: the system is the source of truth (see autostart.py).
        self._autostart_was = autostart.is_enabled()
        self.autostart = tk.BooleanVar(value=self._autostart_was)
        options = [("Sound cues", self.sounds)]
        if indicator.is_supported():
            options.append(("Listening label on screen", self.listening_indicator))
        if autostart.is_supported():
            options.append((autostart.LABEL, self.autostart))
        for row, (text, variable) in enumerate(options, start=2):
            ttk.Checkbutton(box, text=text, variable=variable).grid(
                row=row, column=0, columnspan=3, sticky="w", pady=(12 if row == 2 else 4, 0)
            )

    # ------------------------------------------------------------------ platform list and form

    def _refresh_apps(self) -> None:
        try:
            names = sorted({name for name, _title in self._list_apps() if name})
        except Exception:
            log.exception("Could not list running apps")
            names = []
        self.app_combo.configure(values=names)

    def _refresh_list(self) -> None:
        self.listbox.delete(0, "end")
        for platform in self.data.platforms:
            self.listbox.insert("end", platform.name + ("" if platform.enabled else "  (off)"))
        if self._current is not None and self._current < len(self.data.platforms):
            self.listbox.selection_set(self._current)

    def _on_list_select(self, _event: tk.Event) -> None:
        selection = self.listbox.curselection()
        if selection and selection[0] != self._current:
            self._commit()
            self._select(selection[0])

    def _select(self, index: int) -> None:
        """Show platform ``index`` in the form."""
        self._current = index
        platform = self.data.platforms[index]
        for name, variable in self.fields.items():
            variable.set(getattr(platform, name))
        self.submit_label.set(SUBMIT_LABELS.get(platform.submit_key, SUBMIT_LABELS["enter"]))
        self.after_label.set(AFTER_LABELS.get(platform.after, AFTER_LABELS["previous"]))
        self._show_test_hint()
        self._refresh_list()

    def _commit(self) -> None:
        """Copy the form back into the platform it shows."""
        if self._current is None or self._current >= len(self.data.platforms):
            return
        platform = self.data.platforms[self._current]
        for name, variable in self.fields.items():
            value = variable.get()
            setattr(platform, name, value.strip() if isinstance(value, str) else value)
        platform.submit_key = _invert(SUBMIT_LABELS).get(self.submit_label.get(), "enter")
        platform.after = _invert(AFTER_LABELS).get(self.after_label.get(), "previous")
        if not platform.input_name:
            platform.input_name = TEXT_BOX_PRESETS.get(platform.process_name.lower(), "")
        self._refresh_list()

    def _add(self) -> None:
        self._commit()
        self.data.platforms.append(Platform(name=f"Platform {len(self.data.platforms) + 1}"))
        self._select(len(self.data.platforms) - 1)

    def _remove(self) -> None:
        if self._current is None:
            return
        platform = self.data.platforms[self._current]
        if not messagebox.askyesno("Remove platform", f"Remove '{platform.name}'?", parent=self.win):
            return
        del self.data.platforms[self._current]
        self._current = None
        self._refresh_list()
        if self.data.platforms:
            self._select(0)

    def _test(self) -> None:
        self._commit()
        if self._current is None:
            return
        self.test_result.configure(text="Testing...", style="Hint.TLabel", foreground="")
        self._on_test(copy.deepcopy(self.data.platforms[self._current]), self.show_test_result)

    def _show_test_hint(self) -> None:
        self.test_result.configure(text="Finds the app and focuses its text box.", style="Hint.TLabel", foreground="")

    def show_test_result(self, ok: bool, message: str) -> None:
        if self.win.winfo_exists():
            self.test_result.configure(text=message, style="TLabel", foreground=SUCCESS_COLOR if ok else ERROR_COLOR)

    # ------------------------------------------------------------------ saving

    def _collect(self) -> None:
        """Copy every input into ``self.data``. Raises TclError/ValueError on bad numbers."""
        self._commit()
        self.data.cancel_hotkey = self.cancel_hotkey.get().strip()
        self.data.sounds = self.sounds.get()
        self.data.listening_indicator = self.listening_indicator.get()
        self.data.step_delay_ms = int(self.step_delay.get())

    def _validate(self) -> list[str]:
        errors: list[str] = []
        names = [p.name for p in self.data.platforms]
        if len(set(names)) != len(names):
            errors.append("Platform names must be unique.")

        def parse(combo: str, owner: str) -> frozenset | None:
            # Recorded hotkeys are always valid, but config.json may have been edited by hand.
            try:
                return parse_hotkey(combo)
            except ValueError:
                errors.append(f"{owner}: '{combo}' isn't a valid key combination. Record it again.")
                return None

        taken: dict[frozenset, str] = {}  # hotkey -> what uses it
        if self.data.cancel_hotkey and (keys := parse(self.data.cancel_hotkey, "Cancel hotkey")):
            taken[keys] = "the cancel hotkey"

        for platform in self.data.platforms:
            if not platform.name:
                errors.append("Every platform needs a name.")
            if not platform.enabled:
                continue
            if not (platform.process_name or platform.window_title):
                errors.append(f"{platform.name}: choose the app.")
            if not platform.mic_keys:
                errors.append(f"{platform.name}: set the app's mic shortcut.")
            else:
                parse(platform.mic_keys, platform.name)
            if not platform.hotkey:
                errors.append(f"{platform.name}: set your hotkey.")
            show_owner = f"{platform.name}'s show / hide hotkey"
            for combo, owner in ((platform.hotkey, platform.name), (platform.show_hotkey, show_owner)):
                keys = parse(combo, platform.name) if combo else None
                if keys is None:
                    continue
                if keys in taken:
                    errors.append(f"{platform.name}: {format_hotkey(combo)} is already used by {taken[keys]}.")
                taken[keys] = owner
        return errors

    def _save(self) -> None:
        try:
            self._collect()
        except (tk.TclError, ValueError) as exc:
            self._show_error(f"Invalid value: {exc}")
            return
        errors = self._validate()
        if errors:
            self._show_error("\n".join(errors))
            return
        if self.autostart.get() != self._autostart_was:
            try:
                autostart.set_enabled(self.autostart.get())
            except OSError as exc:
                self._show_error(f"Couldn't change the startup setting: {exc}")
                return
        self._on_save(copy.deepcopy(self.data))
        log.info("Settings saved")
        self.win.destroy()

    def _show_error(self, message: str) -> None:
        log.warning("Settings not saved: %s", message.replace("\n", "; "))
        self.win.lift()
        messagebox.showerror("AI Voice Relay: settings not saved", message, parent=self.win)

    def _close(self) -> None:
        """Closing with the window's X: offer to save rather than silently dropping changes."""
        try:
            self._collect()
            changed = self.data.to_dict() != self._original or self.autostart.get() != self._autostart_was
        except (tk.TclError, ValueError):
            changed = True
        if changed:
            answer = messagebox.askyesnocancel("AI Voice Relay", "Save your changes?", parent=self.win)
            if answer is None:
                return
            if answer:
                self._save()
                return
        self.win.destroy()
