"""The Accessibility permission and the Dock icon."""

from __future__ import annotations

import AppKit
import ApplicationServices


def has_accessibility(ask: bool = False) -> bool:
    """Whether macOS lets this app see and press keys. ``ask`` shows macOS's own prompt if not."""
    options = {ApplicationServices.kAXTrustedCheckOptionPrompt: ask}
    return bool(ApplicationServices.AXIsProcessTrustedWithOptions(options))


def hide_dock_icon() -> None:
    """Live in the menu bar only. Call after Tk starts, which would otherwise show a Dock icon."""
    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
