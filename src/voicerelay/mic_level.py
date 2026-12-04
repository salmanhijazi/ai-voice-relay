"""How loud the microphone is right now, from Windows' own level meter.

This reads the peak meter Windows keeps on the default recording device, the same
one that moves in Sound settings. AI Voice Relay records nothing itself: the meter
only moves while another app (e.g. Claude, while dictating) is using that mic. If
the app uses a different mic, the bars stay flat.

Windows only. macOS keeps no such meter: reading the level there means opening the
mic, with its own permission prompt, so the label shows no bars on a Mac.
"""

from __future__ import annotations

import functools
import logging
import math
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

_RETRY_SECONDS = 5.0  # wait between tries when the mic can't be read


class LevelScale:
    """Turns raw 0..1 peaks into 0..1 bar heights, like a dictation app's meter.

    Loudness is logarithmic, so the scale is too, and it's fixed: a whisper shows
    small bars and talking fills them, however long you whisper. Only the low end
    adapts: it follows the room's background noise, so a noisy room or a hissy mic
    still shows dots while you're quiet. Call it once per frame.
    """

    _QUIETEST = -4.0  # log10 of the lowest peak considered
    _SILENT = -1.92  # log10 of the loudest peak that is always silence (about 0.012)
    _FULL = -0.7  # log10 of the peak that fills a bar (about 0.2): ordinary talking
    _HEADROOM = 0.4  # above the room's noise before a bar grows (2.5x), so breathing stays flat
    _FLOOR_RISE = 0.004  # how fast the noise estimate creeps up per frame (it drops at once)

    def __init__(self) -> None:
        self._floor: float | None = None

    def __call__(self, peak: float) -> float:
        level = math.log10(max(peak, 10**self._QUIETEST))
        if self._floor is None or level < self._floor:
            self._floor = level
        else:
            self._floor += (level - self._floor) * self._FLOOR_RISE
        low = min(max(self._SILENT, self._floor + self._HEADROOM), self._FULL - 0.5)
        return min(1.0, max(0.0, (level - low) / (self._FULL - low)))


class MicMeter:
    """Peak level of the default microphone. ``peak()`` is None where it can't be read.

    Without a usable mic (none plugged in, or disabled), it tries again every few
    seconds rather than on every call, and logs the problem once.
    """

    def __init__(self, open_meter: Callable[[], Any] | None = None) -> None:
        self._open_meter = open_meter or _default_mic_meter
        self._meter: Any = None
        self._supported = open_meter is not None or sys.platform == "win32"
        self._retry_at = 0.0
        self._logged = False

    def peak(self) -> float | None:
        if not self._supported or (self._meter is None and time.monotonic() < self._retry_at):
            return None
        try:
            if self._meter is None:
                self._meter = self._open_meter()
            peak = float(self._meter.GetPeakValue())
        except Exception:
            if not self._logged:
                log.info("Can't read the mic level, so the voice bars stay flat", exc_info=True)
                self._logged = True
            self._meter = None  # e.g. the mic was unplugged: look again in a while
            self._retry_at = time.monotonic() + _RETRY_SECONDS
            return None
        self._logged = False
        return peak

    def reset(self) -> None:
        """Pick up the default mic afresh next time (it may have changed)."""
        self._meter = None
        self._retry_at = 0.0


@functools.cache
def _interfaces() -> tuple[Any, Any]:
    """The Core Audio COM interfaces needed, declared once (comtypes, Windows only)."""
    from ctypes import HRESULT, POINTER, c_float, c_uint, c_void_p
    from ctypes.wintypes import DWORD

    from comtypes import COMMETHOD, GUID, IUnknown

    class IAudioMeterInformation(IUnknown):
        _iid_ = GUID("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
        _methods_ = [COMMETHOD([], HRESULT, "GetPeakValue", (["out"], POINTER(c_float), "peak"))]

    class IMMDevice(IUnknown):
        _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
        _methods_ = [
            COMMETHOD(
                [],
                HRESULT,
                "Activate",
                (["in"], POINTER(GUID), "iid"),
                (["in"], DWORD, "context"),
                (["in"], c_void_p, "params"),
                (["out"], POINTER(POINTER(IUnknown)), "interface"),
            ),
        ]

    class IMMDeviceEnumerator(IUnknown):
        _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        _methods_ = [
            # Not used, but it comes first in the interface, so it must be declared.
            COMMETHOD(
                [], HRESULT, "EnumAudioEndpoints", (["in"], c_uint), (["in"], DWORD), (["out"], POINTER(c_void_p))
            ),
            COMMETHOD(
                [],
                HRESULT,
                "GetDefaultAudioEndpoint",
                (["in"], c_uint, "flow"),
                (["in"], c_uint, "role"),
                (["out"], POINTER(POINTER(IMMDevice)), "device"),
            ),
        ]

    return IMMDeviceEnumerator, IAudioMeterInformation


_com = threading.local()
_CLSID_MM_DEVICE_ENUMERATOR = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
_E_CAPTURE, _E_CONSOLE = 1, 0  # EDataFlow and ERole: the default recording device


def _default_mic_meter() -> Any:
    import ctypes

    import comtypes

    enumerator_interface, meter_interface = _interfaces()
    if not getattr(_com, "ready", False):
        comtypes.CoInitialize()  # once per thread; it stays set up until the app exits
        _com.ready = True
    enumerator = comtypes.CoCreateInstance(
        comtypes.GUID(_CLSID_MM_DEVICE_ENUMERATOR), enumerator_interface, comtypes.CLSCTX_ALL
    )
    device = enumerator.GetDefaultAudioEndpoint(_E_CAPTURE, _E_CONSOLE)
    iid = meter_interface._iid_
    return device.Activate(ctypes.byref(iid), comtypes.CLSCTX_ALL, None).QueryInterface(meter_interface)
