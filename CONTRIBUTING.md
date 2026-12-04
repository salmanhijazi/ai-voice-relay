# Contributing to AI Voice Relay

Thanks for helping! AI Voice Relay is small on purpose, so open an issue to discuss big changes before starting on a PR.

## Development setup

```powershell
git clone https://github.com/salmanhijazi/ai-voice-relay.git
cd ai-voice-relay
py -m venv .venv
.\.venv\Scripts\pip install -e ".[dev]"
```

Run it with debug logging in the console:

```powershell
.\.venv\Scripts\ai-voice-relay --verbose
```

Before opening a PR, run the same checks as CI:

```powershell
.\.venv\Scripts\ruff check .
.\.venv\Scripts\ruff format --check .
.\.venv\Scripts\pytest
```

## Building and releasing

Build the Windows app (the installer also needs [Inno Setup 6](https://jrsoftware.org/isinfo.php)):

```powershell
.\.venv\Scripts\pip install -e ".[build]"
.\.venv\Scripts\python packaging\build.py
```

This writes the app and its downloads to `dist`.

Releases are built by GitHub Actions (`.github/workflows/release.yml`). To publish one, a maintainer:

1. sets `__version__` in `src/voicerelay/__init__.py` (e.g. `"0.2.0"`) and commits it;
2. pushes a matching tag: `git tag v0.2.0` then `git push origin v0.2.0`.

The workflow checks that the tag matches the version, runs lint and tests, builds both downloads and attaches them to a new GitHub Release.

## Code layout

| File | What it does |
|---|---|
| `src/voicerelay/app.py` | Entry point, command line, wiring of the tray, engine and Settings window |
| `src/voicerelay/engine.py` | Core logic: which app is dictating; start, send, cancel and pause |
| `src/voicerelay/hotkeys.py` | System-wide hotkeys (pynput; on macOS, the event tap below) |
| `src/voicerelay/backends/windows.py` | Windows: find, focus and press keys in other apps' windows |
| `src/voicerelay/backends/macos.py` | macOS: the same, as an untested skeleton |
| `src/voicerelay/macos/` | Other macOS-only code: key codes, the event tap for hotkeys, permissions, the label's panel |
| `src/voicerelay/autostart.py` | Start at sign-in (Windows registry, macOS LaunchAgent) |
| `src/voicerelay/config.py` | Settings model, defaults, app presets and JSON storage |
| `src/voicerelay/settings_ui.py` | The Settings window (Tkinter) |
| `src/voicerelay/hotkey_field.py` | The click-and-press hotkey recorder widget |
| `src/voicerelay/tray.py` | Tray icon and menu |
| `src/voicerelay/indicator.py` | The on-screen "Listening in ..." label |
| `src/voicerelay/layered_window.py` | Windows: the see-through, click-through window the label is shown in |
| `src/voicerelay/mic_level.py` | Reads Windows' mic level meter for the label's voice bars |
| `src/voicerelay/icons.py` | The microphone icon, drawn in code |
| `src/voicerelay/sounds.py` | Start, send, cancel and error beeps |
| `packaging/build.py` | Builds the app and its downloads (PyInstaller); its macOS part is untested |
| `packaging/installer.iss` | The Inno Setup installer script |
| `docs/make_screenshots.py` | Regenerates the README images in `docs/images/` after UI changes |

Each module starts with a docstring explaining its job and any non-obvious design decisions. Please keep those up to date.

## Good first contributions

- **App presets.** Tell us the process name, mic shortcut, text box name and mic button names of apps you use (ChatGPT, Codex, Cursor, Gemini, ...), or add them to `TEXT_BOX_PRESETS` and `MIC_BUTTON_PRESETS` in `config.py`.
- **A Linux backend** (X11 via `xdotool`, or Wayland).

## macOS

macOS support is being built by the maintainer, so please open an issue before working on it. The code is a skeleton that has never run on a Mac, and GitHub Actions only tests and builds the Windows app for now.

To check on a real Mac:

- [ ] macOS asks for the Accessibility permission, and hotkeys work once it's granted, without a restart
- [ ] The menu bar icon and its menu work, and Settings opens in front
- [ ] The Settings fields record hotkeys, including ones with Option, and mouse buttons
- [ ] Claude comes to the front, gets its keys, and the previous app comes back (also when Claude was minimized or hidden)
- [ ] Claude's mic shortcut on macOS (the default here is Windows' Ctrl + D)
- [ ] The names of Claude's text box and mic button, and whether the mic's on/off state can be read (`TEXT_BOX_PRESETS`, `MIC_BUTTON_PRESETS`)
- [ ] The tray icon and the listening label follow Claude's mic when dictation is started or stopped in Claude itself
- [ ] The listening label shows above the Dock on the main display, also over full-screen apps, with a sharp timer on Retina screens, and never takes focus or clicks (it has no voice bars on macOS: reading the mic level there means opening the mic)
- [ ] The show/hide hotkey brings Claude forward and puts it back, also when it was minimized or hidden
- [ ] When Claude is minimized, a press shows the minimize animation (Windows hides it): find out whether that can be avoided
- [ ] Starting at sign-in, and only one copy running at a time
- [ ] Keyboard layouts other than US

Then: an Apple Developer account to sign and notarize the app (without it macOS warns people not to open it), and macOS jobs in `ci.yml` and `release.yml`.

## Guidelines

- Keep hotkey callbacks fast: they run on the OS keyboard hook, so they should only queue work.
- Error messages are shown to users, so make them plain and actionable.
- Add or update tests in `tests/` for behaviour changes. Backends are replaced by a fake in tests, so the engine can be tested without touching real windows.
- One feature or fix per PR, with a short description of how you tested it (which app, which OS).

## Reporting bugs

Please include:

- your OS version and the target app with its version;
- your platform settings, from Settings or from `%APPDATA%\AI Voice Relay\config.json`;
- the relevant part of `%APPDATA%\AI Voice Relay\voicerelay.log`. Each hotkey press logs how long every step took.
