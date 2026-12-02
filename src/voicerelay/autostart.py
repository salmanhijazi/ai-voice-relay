"""Start AI Voice Relay when the user signs in.

Windows: the per-user ``Run`` registry key, which needs no admin rights. The installer's
"Start with Windows" checkbox and the Settings checkbox write the same value, so they
always agree.

macOS: a LaunchAgent file in the user's Library folder, which macOS reads at sign-in.

Either way the system's own entry is the single source of truth, not AI Voice Relay's settings.
"""

from __future__ import annotations

import plistlib
import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "AI Voice Relay"
LAUNCH_AGENT_LABEL = "io.github.salmanhijazi.ai-voice-relay"  # also the app's bundle identifier (build.py)

LABEL = (
    "Start AI Voice Relay when Windows starts" if sys.platform == "win32" else "Start AI Voice Relay when you sign in"
)


def is_supported() -> bool:
    return sys.platform in ("win32", "darwin")


def is_enabled() -> bool:
    if sys.platform == "win32":
        return _windows_is_enabled()
    return sys.platform == "darwin" and launch_agent_path().exists()


def set_enabled(enabled: bool) -> None:
    if sys.platform == "win32":
        _windows_set_enabled(enabled)
    elif sys.platform == "darwin":
        set_launch_agent(launch_agent_path(), enabled)


# ---------------------------------------------------------------------- Windows


def launch_command() -> str:
    """The command that starts AI Voice Relay without a console window."""
    if getattr(sys, "frozen", False):  # the packaged AIVoiceRelay.exe
        return f'"{sys.executable}"'
    # A pip install: prefer the windowed launcher pip created next to python.exe.
    scripts = Path(sys.executable).parent
    launcher = scripts / "ai-voice-relayw.exe"
    if launcher.exists():
        return f'"{launcher}"'
    pythonw = scripts / "pythonw.exe"
    return f'"{pythonw if pythonw.exists() else sys.executable}" -m voicerelay'


def _windows_is_enabled() -> bool:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, VALUE_NAME)
            return True
    except FileNotFoundError:
        return False


def _windows_set_enabled(enabled: bool) -> None:
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(key, VALUE_NAME)
            except FileNotFoundError:
                pass


# ---------------------------------------------------------------------- macOS


def launch_agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LAUNCH_AGENT_LABEL}.plist"


def set_launch_agent(path: Path, enabled: bool) -> None:
    """Write or remove the LaunchAgent. Takes effect at the next sign-in."""
    if not enabled:
        path.unlink(missing_ok=True)
        return
    frozen = getattr(sys, "frozen", False)
    agent = {
        "Label": LAUNCH_AGENT_LABEL,
        "ProgramArguments": [sys.executable] if frozen else [sys.executable, "-m", "voicerelay"],
        "RunAtLoad": True,
        "ProcessType": "Interactive",
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(agent))
