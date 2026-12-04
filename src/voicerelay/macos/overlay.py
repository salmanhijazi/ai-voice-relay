"""macOS only: a click-through, always-on-top panel that never takes focus, showing a picture.

The macOS counterpart of ``layered_window``, used for the on-screen listening label.
It's a borderless, see-through ``NSPanel`` that shows on every Space and over
full-screen apps. Like Tk, it runs on the main thread, so it's driven from Tk's ``after``.
Untested on a real Mac (see CONTRIBUTING.md).
"""

from __future__ import annotations

import io
from collections.abc import Callable

import AppKit
from PIL import Image

_MARGIN = 16  # points above the Dock, or the bottom of the screen


class OverlayPanel:
    """Shown at the bottom centre of the main display, just above the Dock, so it never
    jumps between screens as the focus moves."""

    def __init__(self) -> None:
        style = AppKit.NSWindowStyleMaskBorderless | AppKit.NSWindowStyleMaskNonactivatingPanel
        rect = AppKit.NSMakeRect(0, 0, 1, 1)
        panel = AppKit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect, style, AppKit.NSBackingStoreBuffered, False
        )
        panel.setOpaque_(False)
        panel.setBackgroundColor_(AppKit.NSColor.clearColor())
        panel.setHasShadow_(False)
        panel.setIgnoresMouseEvents_(True)  # clicks pass through
        panel.setHidesOnDeactivate_(False)
        panel.setReleasedWhenClosed_(False)  # Python owns it: closing mustn't free it as well
        panel.setLevel_(AppKit.NSStatusWindowLevel)
        panel.setCollectionBehavior_(
            AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
            | AppKit.NSWindowCollectionBehaviorStationary
            | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary
            | AppKit.NSWindowCollectionBehaviorIgnoresCycle
        )
        view = AppKit.NSImageView.alloc().initWithFrame_(rect)
        view.setImageScaling_(AppKit.NSImageScaleAxesIndependently)
        panel.setContentView_(view)
        self._panel = panel
        self._view = view
        self._visible = False

    def show(self, render: Callable[[float], Image.Image]) -> None:
        """Show the picture ``render(scale)`` draws for the screen's pixels per point (2.0 on Retina)."""
        screen = AppKit.NSScreen.screens()[0]  # the main display, with the menu bar (not ``mainScreen``)
        scale = float(screen.backingScaleFactor())
        image = render(scale)
        width, height = image.width / scale, image.height / scale  # in points
        area = screen.visibleFrame()  # leaves out the menu bar and the Dock
        x = area.origin.x + (area.size.width - width) / 2
        y = area.origin.y + _MARGIN  # macOS counts up from the bottom

        png = io.BytesIO()
        image.save(png, "PNG")
        data = png.getvalue()
        picture = AppKit.NSImage.alloc().initWithData_(AppKit.NSData.dataWithBytes_length_(data, len(data)))
        picture.setSize_(AppKit.NSMakeSize(width, height))
        self._view.setImage_(picture)
        self._panel.setFrame_display_(AppKit.NSMakeRect(x, y, width, height), True)
        if not self._visible:
            self._panel.orderFrontRegardless()  # in front without making AI Voice Relay the active app
            self._visible = True

    def hide(self) -> None:
        self._panel.orderOut_(None)
        self._visible = False

    def destroy(self) -> None:
        self._panel.close()
