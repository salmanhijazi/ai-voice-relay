"""Start AI Voice Relay when the user signs in to Windows.

Uses the per-user ``Run`` registry key, the standard place for this, which needs
no admin rights. The registry is the single source of truth: the installer's
"Start with Windows" checkbox and the Settings checkbox write the same value,
so they always agree.
"""

from __future__ import annotations

import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "AI Voice Relay"


def is_supported() -> bool:
    return sys.platform == "win32"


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


def is_enabled() -> bool:
    if not is_supported():
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, VALUE_NAME)
            return True
    except FileNotFoundError:
        return False


def set_enabled(enabled: bool) -> None:
    if not is_supported():
        return
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(key, VALUE_NAME)
            except FileNotFoundError:
                pass
