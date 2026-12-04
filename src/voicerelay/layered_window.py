"""Windows only: a click-through, always-on-top window that never takes focus, showing a picture.

Used for the on-screen listening label. The picture is handed to ``UpdateLayeredWindow``
with per-pixel alpha, which gives smooth, see-through edges. The window lives on the
Tk thread; Tk's message loop dispatches its messages.
"""

from __future__ import annotations

import ctypes
from collections.abc import Callable
from ctypes import wintypes
from typing import Any

import win32con
import win32gui
from PIL import Image, ImageChops

# Private WinDLL instances: pynput sets argtypes on the shared ``ctypes.windll`` ones.
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
_shcore = ctypes.WinDLL("shcore")

_WS_EX_NOACTIVATE = 0x08000000
_HWND_TOPMOST = -1
_SWP_NOSIZE, _SWP_NOMOVE, _SWP_NOACTIVATE, _SWP_SHOWWINDOW = 0x0001, 0x0002, 0x0010, 0x0040
_MONITOR_DEFAULTTOPRIMARY = 1
_MDT_EFFECTIVE_DPI = 0
_AC_SRC_OVER, _AC_SRC_ALPHA = 0, 1
_ULW_ALPHA = 2
_BI_RGB = 0
_DIB_RGB_COLORS = 0


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


def _declare(function: Any, restype: Any, *argtypes: Any) -> None:
    function.restype = restype
    function.argtypes = argtypes


_HWND, _HANDLE, _UINT, _DWORD, _BOOL = wintypes.HWND, wintypes.HANDLE, wintypes.UINT, wintypes.DWORD, wintypes.BOOL
_PTR = ctypes.c_void_p
_declare(_user32.MonitorFromPoint, _HANDLE, wintypes.POINT, _DWORD)
_declare(_user32.GetMonitorInfoW, _BOOL, _HANDLE, ctypes.POINTER(_MONITORINFO))
_declare(_user32.GetDC, _HANDLE, _HWND)
_declare(_user32.ReleaseDC, ctypes.c_int, _HWND, _HANDLE)
_declare(_user32.UpdateLayeredWindow, _BOOL, _HWND, _HANDLE, _PTR, _PTR, _HANDLE, _PTR, _DWORD, _PTR, _DWORD)
_declare(_user32.SetWindowPos, _BOOL, _HWND, _HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, _UINT)
_declare(_user32.ShowWindow, _BOOL, _HWND, ctypes.c_int)
_declare(_gdi32.CreateCompatibleDC, _HANDLE, _HANDLE)
_declare(_gdi32.CreateDIBSection, _HANDLE, _HANDLE, _PTR, _UINT, ctypes.POINTER(_PTR), _HANDLE, _DWORD)
_declare(_gdi32.SelectObject, _HANDLE, _HANDLE, _HANDLE)
_declare(_gdi32.DeleteObject, _BOOL, _HANDLE)
_declare(_gdi32.DeleteDC, _BOOL, _HANDLE)
_declare(_shcore.GetDpiForMonitor, ctypes.c_long, _HANDLE, ctypes.c_int, ctypes.POINTER(_UINT), ctypes.POINTER(_UINT))

_CLASS_NAME = "AIVoiceRelayLayeredWindow"


def _window_proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
    return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)


def _register_class() -> int:
    instance = win32gui.GetModuleHandle(None)
    wc = win32gui.WNDCLASS()
    wc.lpszClassName = _CLASS_NAME
    wc.lpfnWndProc = _window_proc
    wc.hInstance = instance
    try:
        win32gui.RegisterClass(wc)
    except win32gui.error:
        pass  # registered already, by an earlier window
    return instance


class LayeredWindow:
    """Shown at the bottom centre of the main display, just above the taskbar.

    Always the main display: following the window in front would make it jump between
    screens as the app takes the focus and gives it back.
    """

    def __init__(self) -> None:
        instance = _register_class()
        ex_style = (
            win32con.WS_EX_LAYERED
            | win32con.WS_EX_TRANSPARENT  # clicks pass through
            | win32con.WS_EX_TOPMOST
            | win32con.WS_EX_TOOLWINDOW  # no taskbar button, not in Alt+Tab
            | _WS_EX_NOACTIVATE
        )
        self.hwnd = win32gui.CreateWindowEx(
            ex_style, _CLASS_NAME, "", win32con.WS_POPUP, 0, 0, 1, 1, 0, 0, instance, None
        )
        self._visible = False

    def show(self, render: Callable[[float], Image.Image]) -> None:
        """Show the picture ``render(scale)`` draws for the main display's scaling (1.0 at 100%)."""
        scale, (left, _top, right, bottom) = self._monitor()
        image = render(scale)
        x = (left + right - image.width) // 2
        y = bottom - image.height - round(16 * scale)
        self._paint(image, x, y)
        if not self._visible:
            flags = _SWP_NOACTIVATE | _SWP_NOMOVE | _SWP_NOSIZE | _SWP_SHOWWINDOW
            if not _user32.SetWindowPos(self.hwnd, _HWND_TOPMOST, 0, 0, 0, 0, flags):
                raise ctypes.WinError(ctypes.get_last_error())
            self._visible = True

    def hide(self) -> None:
        _user32.ShowWindow(self.hwnd, win32con.SW_HIDE)
        self._visible = False

    def destroy(self) -> None:
        win32gui.DestroyWindow(self.hwnd)

    @staticmethod
    def _monitor() -> tuple[float, tuple[int, int, int, int]]:
        """Scale and work area (left, top, right, bottom) of the main display."""
        monitor = _user32.MonitorFromPoint(wintypes.POINT(0, 0), _MONITOR_DEFAULTTOPRIMARY)  # (0, 0) is on it
        info = _MONITORINFO(ctypes.sizeof(_MONITORINFO))
        _user32.GetMonitorInfoW(monitor, ctypes.byref(info))
        dpi_x, dpi_y = _UINT(96), _UINT(96)
        _shcore.GetDpiForMonitor(monitor, _MDT_EFFECTIVE_DPI, ctypes.byref(dpi_x), ctypes.byref(dpi_y))
        work = info.rcWork
        return dpi_x.value / 96, (work.left, work.top, work.right, work.bottom)

    def _paint(self, image: Image.Image, x: int, y: int) -> None:
        r, g, b, a = image.convert("RGBA").split()
        r, g, b = (ImageChops.multiply(channel, a) for channel in (r, g, b))
        data = Image.merge("RGBA", (b, g, r, a)).tobytes()  # premultiplied BGRA, as Windows wants

        # Negative height: rows top to bottom, like Pillow's.
        header = _BITMAPINFOHEADER(ctypes.sizeof(_BITMAPINFOHEADER), image.width, -image.height, 1, 32, _BI_RGB)
        screen = _user32.GetDC(None)
        memory = _gdi32.CreateCompatibleDC(screen)
        bits = _PTR()
        bitmap = _gdi32.CreateDIBSection(memory, ctypes.byref(header), _DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
        try:
            if not bitmap or not bits:
                raise ctypes.WinError(ctypes.get_last_error())
            ctypes.memmove(bits, data, len(data))
            previous = _gdi32.SelectObject(memory, bitmap)
            blend = _BLENDFUNCTION(_AC_SRC_OVER, 0, 255, _AC_SRC_ALPHA)
            ok = _user32.UpdateLayeredWindow(
                self.hwnd,
                screen,
                ctypes.byref(wintypes.POINT(x, y)),
                ctypes.byref(wintypes.SIZE(image.width, image.height)),
                memory,
                ctypes.byref(wintypes.POINT(0, 0)),
                0,
                ctypes.byref(blend),
                _ULW_ALPHA,
            )
            _gdi32.SelectObject(memory, previous)
            if not ok:
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            if bitmap:
                _gdi32.DeleteObject(bitmap)
            _gdi32.DeleteDC(memory)
            _user32.ReleaseDC(None, screen)
