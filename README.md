# AI Voice Relay

[![CI](https://github.com/salmanhijazi/ai-voice-relay/actions/workflows/ci.yml/badge.svg)](https://github.com/salmanhijazi/ai-voice-relay/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/salmanhijazi/ai-voice-relay)](https://github.com/salmanhijazi/ai-voice-relay/releases/latest)
[![Platform: Windows](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D6)](#install)
[![macOS: coming](https://img.shields.io/badge/macOS-coming-lightgrey)](#macos)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**Talk to Claude, Codex or any other desktop AI app without switching to it.**

Press a global hotkey, and AI Voice Relay turns on the app's own dictation. Keep working in other windows while you talk. Press the hotkey again, and AI Voice Relay stops the mic and sends the message, and you never leave the window you were in.

```
Ctrl+Alt+1  ->  Claude's mic turns on   (you stay where you are, keep talking)
Ctrl+Alt+1  ->  Claude's mic turns off, message is sent
```

- **No Alt-Tab.** AI Voice Relay brings the app forward for a split second, presses its keys and puts you back.
- **Uses the app's own speech recognition.** You get the same languages and accuracy as clicking the mic yourself.
- **See when it's listening.** A small label on screen shows which app is listening, for how long, and bars that move with your voice.
- **Cancel and start over.** One hotkey stops the mic and clears what was dictated, without sending.
- **Any number of apps.** Add a "platform" for each app, with its own hotkey and mic shortcut.
- **Tiny and local.** No account, no network calls, and it never records: the app does the listening. AI Voice Relay presses keys and watches the app's mic button.

> Status: early (v0.3), **Windows 10 and 11**. **[macOS is coming](#macos)**; releases are Windows-only for now.

## How it works

For each press of a platform's hotkey, AI Voice Relay:

1. Finds the app's window by its process name and brings it to the front.
2. For apps it knows, such as Claude, focuses the chat box through Windows UI Automation.
3. Presses the app's mic shortcut (e.g. `Ctrl+D` in Claude). On the second press, it also presses the send key.
4. Switches back to the window you were using. If the app was minimized, it's minimized again.

For apps it knows, such as Claude, AI Voice Relay also reads whether the app's mic is really on: only the on/off state of its mic button, through Windows UI Automation. It checks whenever the app is open, every second or two, so starting or stopping the mic inside the app shows up within about two seconds, and if you started dictation in the app yourself, the hotkey stops and sends it.

This all happens in roughly 100 to 250 ms, usually while you're still holding the hotkey, so you can start talking right away.

While an app is listening, a small label sits at the bottom of your main display, just above the taskbar, with how long you've been talking and a few bars that move with your voice:

<p align="center"><img src="docs/images/listening-label.png" alt="The on-screen label: a red mic badge, &quot;Listening in Claude&quot;, a 0:42 timer and voice bars" width="268"></p>

It never takes focus, and clicks pass through it. It follows the app's real mic, so it also appears when you start dictation in Claude yourself, and goes away when you stop it there. The bars come from Windows' level meter on your default recording device: AI Voice Relay never records anything itself. If the app uses a different mic, the bars stay flat. You can turn the label off in Settings.

The tray icon shows the state too, and short beeps confirm each start and send:

<p align="center"><img src="docs/images/tray-states.png" alt="Tray icon states: blue-grey when ready, red while dictating, crossed out when paused" width="420"></p>

## Install

Download the latest release from the [Releases page](https://github.com/salmanhijazi/ai-voice-relay/releases):

- **`AIVoiceRelay-x.y.z-setup.exe`** installs AI Voice Relay for your user account, with no admin rights needed. It adds a Start menu entry and offers to start AI Voice Relay with Windows.
- **`AIVoiceRelay-x.y.z-portable.zip`** needs no installation: unzip it anywhere and run `AIVoiceRelay.exe`.

AI Voice Relay then appears in the system tray. Right-click its icon for Settings.

> **"Windows protected your PC"?** Releases aren't code-signed yet, so Windows SmartScreen warns about them. Click **More info**, then **Run anyway**. Future releases are planned to be signed through the SignPath Foundation (see [Code signing policy](#code-signing-policy)). You can also read the source and build it yourself (see below).

Every release is built from this repository's source by [GitHub Actions](.github/workflows/release.yml), never on a personal machine.

### macOS

**macOS support is coming.** The maintainer is working on it: the first code is in this repository, but it hasn't been tried on a Mac, so there's no Mac download yet. When it's ready, each release will include macOS downloads (`AIVoiceRelay-x.y.z-macos-arm64.dmg` for Apple silicon, `-x86_64` for Intel) next to the Windows files, built from the same code. To hear when it lands, click **Watch → Custom → Releases** at the top of this page. If you'd like to help, please comment on or open an issue first, so we don't build it twice.

### Run from source

Requires Python 3.10+.

```powershell
git clone https://github.com/salmanhijazi/ai-voice-relay.git
cd ai-voice-relay
py -m venv .venv
.\.venv\Scripts\pip install -e .
.\.venv\Scripts\ai-voice-relayw
```

Use `ai-voice-relay` instead of `ai-voice-relayw` to see the log in a console.

## Setup

Right-click the tray icon, then choose **Settings**.

<p align="center"><img src="docs/images/settings.png" alt="The Settings window: the Claude platform with its hotkey, mic shortcut and send key, and the general options" width="600"></p>

Each platform has:

| Setting | Example (Claude) | Meaning |
|---|---|---|
| App | `claude` | Process name of the app. **Refresh** lists running apps. |
| Your hotkey | Ctrl + Alt + 1 | Click the field and press your keys, or a mouse button (see below). Press once to start dictating, again to send. |
| App's mic shortcut | Ctrl + D | The shortcut the app itself uses to toggle its microphone. |
| Send with | Enter | The key that sends a message in that app, or "Don't send" to only stop the mic. |
| Afterwards | Switch back to my previous window | Or minimize the app, or leave it in front. A minimized app is always minimized again. |
| Show / hide hotkey | (none) | Optional. Brings the app to the front and back, see [Picking a chat first](#picking-a-chat-first). |

**Test** brings the app forward and focuses its text box without pressing anything, and leaves it in front so you can check where the cursor is.

AI Voice Relay keeps its hotkeys to itself: the window in front never receives them, so a hotkey can't also trigger one of that app's own shortcuts.

For known apps, AI Voice Relay also focuses the chat box before pressing the mic shortcut and reads the state of the app's mic button (see `TEXT_BOX_PRESETS` and `MIC_BUTTON_PRESETS` in `config.py`). Two advanced options exist only in `config.json`: `window_title`, to pick one of several windows of the same app, and `input_name`, to set the accessible name of the text box to focus.

**Mouse buttons and extra keys.** The hotkey can be middle click or a mouse's side buttons, Mouse Button 4 (back) or 5 (forward), alone or with Ctrl, Alt, Shift or Win. While it's a hotkey, the button no longer does its usual job (such as opening links in a new tab, or "forward" in your browser); add a modifier, e.g. Ctrl + Middle Click, to keep the plain click. Left and right click and scrolling can't be used. Other buttons, macro keys or single-key pads work if their software (e.g. Razer Synapse) sets them to send a key: F13 to F24 are ideal, since no keyboard has them, and they need no Ctrl or Alt. On Windows, volume and media keys can be hotkeys too, e.g. Volume Mute; they then stop doing their usual job, except while AI Voice Relay is paused.

### Picking a chat first

Give a platform a **Show / hide hotkey** to bring the app to the front without dictating, for example to pick the chat you want to talk to. Press it again to switch back to your window; if the app was minimized, it's minimized again. If you switched to the app yourself, there's nothing to go back to, so the hotkey leaves it be. While the app is in front, however it got there, your dictation hotkey works right there without switching windows: show the app, pick a chat, press your hotkey and talk, press it again to send, then press the show / hide hotkey to go back.

To switch chats, use the app's own shortcuts. In Claude these are Ctrl + Tab and Ctrl + Shift + Tab. For example, with a Razer volume knob set up in Synapse:

| Knob | Sends | Does |
|---|---|---|
| Press | Ctrl + Alt + S | Your hotkey: start dictating, or stop and send |
| Double press | Ctrl + Alt + M | Show / hide hotkey: bring Claude forward, or back |
| Turn right / left | Ctrl + Tab / Ctrl + Shift + Tab | Next / previous chat in Claude |

General settings:

- **Cancel hotkey** (`<ctrl>+<alt>+x`): stops the mic without sending, and empties the app's text box, so you can start over. Ctrl + Z in the app brings the text back. The box is only emptied in apps whose text box AI Voice Relay knows (such as Claude), never anywhere else; in other apps the text stays. It can also be a mouse button, which keeps its usual job while nothing is dictating.
- **Step delay**: the pause between AI Voice Relay's steps. Raise it if an app misses keys.
- **Sound cues**: turn the beeps on or off.
- **Listening label on screen**: turn the "Listening in …" label on or off.
- **Start AI Voice Relay when Windows starts**.

Settings are stored in `%APPDATA%\AI Voice Relay\config.json`, and the log in `%APPDATA%\AI Voice Relay\voicerelay.log`. If you edit `config.json` by hand, key combinations use [pynput's format](https://pynput.readthedocs.io/en/latest/keyboard.html#global-hotkeys): modifiers and special keys in angle brackets (`<ctrl>`, `<alt>`, `<shift>`, `<f9>`, `<space>`, `<enter>`), letters and digits as-is, joined with `+`, for example `<ctrl>+<alt>+1`. Hotkeys may also use `<mouse3>` (middle click), `<mouse4>` or `<mouse5>`, for example `<mouse5>` or `<ctrl>+<mouse3>`, and on Windows volume and media keys such as `<media_volume_mute>`, `<media_volume_up>` and `<media_volume_down>`.

### Finding an app's settings

- **Process name:** pick it from the list in Settings, or run `ai-voice-relay --list-apps` while the app is open.
- **Mic shortcut:** check the app's keyboard-shortcut list or the tooltip on its mic button.

## Known limitations

- **The app must be open.** Its window can be behind others or minimized, but it can't be closed to the tray.
- **Mic state is only read from known apps.** For Claude, toggling the mic by hand stays in sync. For other apps AI Voice Relay tracks the state itself, so if you also toggle the mic by hand, press the hotkey once more to get back in sync.
- **Speech goes through the app.** Speech recognition, and its privacy terms, are the app's, not AI Voice Relay's.
- **Focus switches briefly.** Windows doesn't let one app press keys in another app's background window, so the target app takes focus for a fraction of a second. If the app is minimized or hidden behind other windows, you won't see this: its animation is switched off, and apps whose windows already support it (Claude's do) are made fully transparent until they're sent back. If part of the app is showing, it comes forward for that moment.
- **One copy at a time.** Starting AI Voice Relay while it's already running does nothing; look for its icon in the tray.

## Roadmap

Ideas welcome, as issues or PRs:

- [ ] Spoken triggers ("start Claude" / "send Claude") through a small offline keyword spotter
- [ ] Pick the chat or session by name ("send to marketing")
- [ ] Optional fully offline mode with a local Whisper model
- [ ] Ready-made presets for popular apps (Claude, Codex, ChatGPT, Cursor, ...)
- [ ] **macOS support: coming**, by the maintainer (a skeleton is in place, see [CONTRIBUTING.md](CONTRIBUTING.md#macos)). Please open an issue before working on it.
- [ ] Code-signed releases (in progress, see below) and winget packaging
- [ ] Possibly a Rust + Tauri port for a smaller download

## Privacy

This program will not transfer any information to other networked systems unless specifically requested by the user or the person installing or operating it.

AI Voice Relay itself makes no network connections and doesn't record or process audio. It presses keys in the apps you configure and, for apps it knows, reads whether their mic button is on (through Windows UI Automation). It never reads the text of your chats. While the listening label is shown, it reads Windows' mic level meter, a single loudness number, to draw the voice bars. Your speech is handled by those apps' own dictation features and is subject to their privacy policies. The local log file contains hotkey events and timings, not what you said.

## Code signing policy

Free code signing provided by [SignPath.io](https://about.signpath.io/), certificate by [SignPath Foundation](https://signpath.org/). *(Application in progress: releases are unsigned until it's approved.)*

- **Committers and reviewers:** [@salmanhijazi](https://github.com/salmanhijazi)
- **Approvers:** [@salmanhijazi](https://github.com/salmanhijazi)

Only builds produced by this repository's [release workflow](.github/workflows/release.yml) from tagged source code are signed, and every release is approved manually. Changes from contributors other than committers are reviewed before merging.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Bug reports with your log file (`%APPDATA%\AI Voice Relay\voicerelay.log`) and the app you were targeting are especially helpful.

## License

[MIT](LICENSE)
