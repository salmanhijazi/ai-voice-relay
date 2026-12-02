"""macOS-only pieces, kept apart so the rest of the code is the same on every system.

Status: a skeleton. Written, but never tried by a person on a real Mac.

* ``keys``: key, modifier and mouse-button codes. Plain data, importable anywhere.
* ``event_tap``: sees key and mouse presses system-wide, for hotkeys.
* ``system``: the Accessibility permission and hiding the Dock icon.

Finding, focusing and typing into other apps lives in ``voicerelay.backends.macos``.
"""
