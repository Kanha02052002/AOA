"""The notification area icon, straight on the Win32 API."""

from __future__ import annotations

import ctypes as C
import time
from ctypes import wintypes as W

from . import artwork, menu

user32 = C.WinDLL("user32", use_last_error=True)
gdi32 = C.WinDLL("gdi32", use_last_error=True)
shell32 = C.WinDLL("shell32", use_last_error=True)
kernel32 = C.WinDLL("kernel32", use_last_error=True)

LRESULT = C.c_ssize_t
WindowProc = C.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
WM_DESTROY, WM_ENDSESSION, WM_TIMER = 0x0002, 0x0016, 0x0113
WM_TRAY, WM_REFRESH, WM_BALLOON = 0x8001, 0x8002, 0x8003
WM_CONTEXTMENU, NIN_SELECT, NIN_KEYSELECT, NIN_BALLOONUSERCLICK = 0x007B, 0x0400, 0x0401, 0x0405
NIM_ADD, NIM_MODIFY, NIM_DELETE, NIM_SETVERSION = range(4)
REFRESH_MS = 15000


class _Class(C.Structure):
    _fields_ = [
        ("style", W.UINT), ("proc", WindowProc), ("class_extra", C.c_int), ("window_extra", C.c_int), ("instance", W.HINSTANCE),
        ("icon", W.HICON), ("cursor", W.HANDLE), ("background", W.HBRUSH), ("menu", W.LPCWSTR), ("name", W.LPCWSTR),
    ]  # fmt: skip


class _IconData(C.Structure):
    _fields_ = [
        ("size", W.DWORD), ("window", W.HWND), ("id", W.UINT), ("flags", W.UINT), ("message", W.UINT), ("icon", W.HICON),
        ("tip", W.WCHAR * 128), ("state", W.DWORD), ("state_mask", W.DWORD), ("info", W.WCHAR * 256), ("version", W.UINT),
        ("info_title", W.WCHAR * 64), ("info_flags", W.DWORD), ("guid", C.c_byte * 16), ("balloon_icon", W.HICON),
    ]  # fmt: skip


class _IconInfo(C.Structure):
    _fields_ = [("icon", W.BOOL), ("x", W.DWORD), ("y", W.DWORD), ("mask", W.HBITMAP), ("color", W.HBITMAP)]


class _BitmapInfo(C.Structure):
    _fields_ = [
        ("size", W.DWORD), ("width", W.LONG), ("height", W.LONG), ("planes", W.WORD), ("bits", W.WORD), ("compression", W.DWORD),
        ("image", W.DWORD), ("xppm", W.LONG), ("yppm", W.LONG), ("used", W.DWORD), ("important", W.DWORD), ("colors", W.DWORD * 3),
    ]  # fmt: skip


def _declare(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype, function.argtypes = result, arguments


_declare(user32, "DefWindowProcW", LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
_declare(user32, "RegisterClassW", W.ATOM, C.POINTER(_Class))
_declare(user32, "CreateWindowExW", W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, *[C.c_int] * 4, W.HWND, W.HMENU, W.HINSTANCE, C.c_void_p)
_declare(user32, "CreatePopupMenu", W.HMENU)
_declare(user32, "AppendMenuW", W.BOOL, W.HMENU, W.UINT, C.c_size_t, W.LPCWSTR)
_declare(user32, "DestroyMenu", W.BOOL, W.HMENU)
_declare(user32, "TrackPopupMenu", W.BOOL, W.HMENU, W.UINT, C.c_int, C.c_int, C.c_int, W.HWND, C.c_void_p)
_declare(user32, "PostMessageW", W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
_declare(user32, "SetTimer", C.c_size_t, W.HWND, C.c_size_t, W.UINT, C.c_void_p)
_declare(user32, "CreateIconIndirect", W.HICON, C.POINTER(_IconInfo))
_declare(user32, "SetForegroundWindow", W.BOOL, W.HWND)
_declare(user32, "DestroyWindow", W.BOOL, W.HWND)
_declare(user32, "GetMessageW", C.c_int, C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT)
_declare(user32, "DispatchMessageW", LRESULT, C.POINTER(W.MSG))
_declare(gdi32, "CreateDIBSection", W.HBITMAP, W.HDC, C.c_void_p, W.UINT, C.POINTER(C.c_void_p), W.HANDLE, W.DWORD)
_declare(gdi32, "CreateBitmap", W.HBITMAP, C.c_int, C.c_int, W.UINT, W.UINT, C.c_void_p)
_declare(gdi32, "DeleteObject", W.BOOL, W.HGDIOBJ)
_declare(shell32, "Shell_NotifyIconW", W.BOOL, W.DWORD, C.POINTER(_IconData))
_declare(kernel32, "GetModuleHandleW", W.HMODULE, W.LPCWSTR)


def make_icon(size: int, awake: bool) -> int:
    header = _BitmapInfo(size=40, width=size, height=-size, planes=1, bits=32)
    bits = C.c_void_p()
    color = gdi32.CreateDIBSection(None, C.byref(header), 0, C.byref(bits), None, 0)
    if not color:
        raise C.WinError(C.get_last_error())
    mask = gdi32.CreateBitmap(size, size, 1, 1, bytes((size + 15) // 16 * 2 * size))
    try:
        C.memmove(bits, artwork.bgra(size, awake), size * size * 4)
        icon = user32.CreateIconIndirect(C.byref(_IconInfo(True, 0, 0, mask, color)))
        if not icon:
            raise C.WinError(C.get_last_error())
        return icon
    finally:
        gdi32.DeleteObject(color)
        gdi32.DeleteObject(mask)


class Tray:
    """`app` answers `ask(message)`, `status()`, `open_panel()`,
    `act(action)`, `quitting()` and `log(text)`."""

    def __init__(self, app):
        self.app = app
        size = user32.GetSystemMetrics(49) or 16  # SM_CXSMICON
        self.icons = {awake: make_icon(size, awake) for awake in (False, True)}
        self._proc = WindowProc(self._window)  # Kept: Windows calls it for the window's whole life.
        self._large_icon = make_icon(user32.GetSystemMetrics(11) or 32, True)  # SM_CXICON
        self._balloons: "list[tuple[str, str, bool]]" = []
        instance = kernel32.GetModuleHandleW(None)
        self._created = user32.RegisterWindowMessageW("TaskbarCreated")
        user32.RegisterClassW(C.byref(_Class(proc=self._proc, instance=instance, name="AoATray")))
        self.window = user32.CreateWindowExW(0, "AoATray", "AoA", 0, 0, 0, 0, 0, None, None, instance, None)
        if not self.window:
            raise C.WinError(C.get_last_error())
        self._add()
        user32.SetTimer(self.window, 1, REFRESH_MS, None)

    # From any thread

    def refresh(self) -> None:
        user32.PostMessageW(self.window, WM_REFRESH, 0, 0)

    def balloon(self, title: str, body: str, sound: bool) -> None:
        self._balloons.append((title, body, sound))
        user32.PostMessageW(self.window, WM_BALLOON, 0, 0)

    # The window's own thread

    def run(self) -> None:
        message = W.MSG()
        while user32.GetMessageW(C.byref(message), None, 0, 0) > 0:
            user32.DispatchMessageW(C.byref(message))

    def _data(self, flags: int) -> _IconData:
        return _IconData(size=C.sizeof(_IconData), window=self.window, id=1, flags=flags, message=WM_TRAY)

    def _add(self) -> None:
        data = self._filled()
        shell32.Shell_NotifyIconW(NIM_ADD, C.byref(data))
        data.version = 4
        shell32.Shell_NotifyIconW(NIM_SETVERSION, C.byref(data))

    def _filled(self) -> _IconData:
        status = self.app.status()
        data = self._data(1 | 2 | 4 | 0x80)  # message, icon, tip, show the tip
        data.icon = self.icons[status["running"]]
        data.tip = menu.shorten(menu.title(status, time.time()) + (" (needs attention)" if status["warnings"] else ""), 127)
        return data

    def _window(self, window, message, wparam, lparam):
        try:
            if message == WM_TRAY:
                event = lparam & 0xFFFF
                if event in (NIN_SELECT, NIN_KEYSELECT, NIN_BALLOONUSERCLICK):
                    self.app.open_panel()
                elif event == WM_CONTEXTMENU:
                    # Version 4 packs the anchor point into wparam.
                    self._menu(C.c_short(wparam & 0xFFFF).value, C.c_short(wparam >> 16 & 0xFFFF).value)
                return 0
            if message in (WM_REFRESH, WM_TIMER):
                if self.app.quitting():
                    user32.DestroyWindow(window)
                else:
                    shell32.Shell_NotifyIconW(NIM_MODIFY, C.byref(self._filled()))
                return 0
            if message == WM_BALLOON:
                while self._balloons:
                    data = self._data(0x10)
                    title, body, sound = self._balloons.pop(0)
                    data.balloon_icon = self._large_icon
                    # Our icon, large, and nothing during quiet hours.
                    data.info_flags = 0x04 | 0x20 | 0x80 | (0 if sound else 0x10)
                    data.info_title, data.info = menu.shorten(title, 63), menu.shorten(body, 255)
                    shell32.Shell_NotifyIconW(NIM_MODIFY, C.byref(data))
                return 0
            if message == self._created and self._created:
                self._add()  # Explorer restarted and forgot every icon.
                return 0
            if message == WM_ENDSESSION and wparam:
                self.app.ask({"cmd": "quit"})
                return 0
            if message == WM_DESTROY:
                shell32.Shell_NotifyIconW(NIM_DELETE, C.byref(self._data(0)))
                user32.PostQuitMessage(0)
                return 0
        except Exception as error:
            self.app.log(f"tray error: {error!r}")
            return 0
        return user32.DefWindowProcW(window, message, wparam, lparam)

    def _menu(self, x: int, y: int) -> None:
        actions: "list[tuple]" = []
        handle = self._build(menu.build(self.app.status(), time.time()), actions)
        try:
            user32.SetForegroundWindow(self.window)  # Or the menu stays open on a click elsewhere.
            chosen = user32.TrackPopupMenu(handle, 0x0100 | 0x0002, x, y, 0, self.window, None)  # Return the choice; right button too.
        finally:
            user32.DestroyMenu(handle)
        if chosen:
            self.app.act(actions[chosen - 1])

    def _build(self, items, actions) -> int:
        handle = user32.CreatePopupMenu()
        for item in items:
            text = item.label.replace("&", "&&")
            if not item.label:
                user32.AppendMenuW(handle, 0x800, 0, None)
            elif item.children:
                user32.AppendMenuW(handle, 0x10, self._build(item.children, actions), text)
            elif item.action:
                actions.append(item.action)
                user32.AppendMenuW(handle, 8 if item.checked else 0, len(actions), text)
            else:
                user32.AppendMenuW(handle, 1, 0, text)  # Greyed out.
        return handle
