"""Small, optional Windows integrations; other platforms use native defaults."""
from __future__ import annotations

import ctypes
from functools import lru_cache
import sys

APP_ID = "FlowWriter.Studio"


@lru_cache(maxsize=1)
def user32():
    api = ctypes.WinDLL("user32", use_last_error=True)
    for name, args, result in (
        ("GetForegroundWindow", [], ctypes.c_void_p),
        ("IsWindow", [ctypes.c_void_p], ctypes.c_int),
        ("IsIconic", [ctypes.c_void_p], ctypes.c_int),
        ("ShowWindow", [ctypes.c_void_p, ctypes.c_int], ctypes.c_int),
        ("SetForegroundWindow", [ctypes.c_void_p], ctypes.c_int),
        ("AllowSetForegroundWindow", [ctypes.c_uint32], ctypes.c_int),
        ("GetWindowTextW", [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int], ctypes.c_int),
        ("GetClassNameW", [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int], ctypes.c_int),
        ("GetAsyncKeyState", [ctypes.c_int], ctypes.c_short),
        ("OpenClipboard", [ctypes.c_void_p], ctypes.c_int),
        ("CloseClipboard", [], ctypes.c_int),
        ("GetClipboardSequenceNumber", [], ctypes.c_uint32),
    ):
        function = getattr(api, name)
        function.argtypes, function.restype = args, result
    return api


def configure_process():
    if sys.platform != "win32":
        return
    shell = ctypes.WinDLL("shell32")
    shell.SetCurrentProcessExplicitAppUserModelID.argtypes = [ctypes.c_wchar_p]
    shell.SetCurrentProcessExplicitAppUserModelID.restype = ctypes.c_long
    shell.SetCurrentProcessExplicitAppUserModelID(APP_ID)


def allow_foreground_activation(pid: int) -> None:
    if sys.platform == "win32":
        user32().AllowSetForegroundWindow(pid)


def wait_for_frame() -> None:
    """Wait until Windows has drawn the last change, such as a window that was just hidden (about 1/60 s)."""
    if sys.platform == "win32":
        try:
            ctypes.WinDLL("dwmapi").DwmFlush()
        except (OSError, AttributeError):
            pass


def apply_titlebar(window_id: int, dark: bool, caption: str, text: str, border: str) -> bool:
    """Colour the native caption to match the theme; explicit colors are supported on Windows 11."""
    if sys.platform != "win32":
        return False
    try:
        api = ctypes.WinDLL("dwmapi")
        function = api.DwmSetWindowAttribute
        function.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        function.restype = ctypes.c_long
        success = False

        def colorref(value: str) -> int:   # '#RRGGBB' to Windows' 0x00BBGGRR
            return int(value[5:7] + value[3:5] + value[1:3], 16)
        for attribute, value in ((20, int(dark)), (35, colorref(caption)), (36, colorref(text)), (34, colorref(border))):
            data = ctypes.c_uint32(value)
            success |= function(window_id, attribute, ctypes.byref(data), ctypes.sizeof(data)) == 0
        return success
    except (OSError, AttributeError):
        return False
