"""Mute state of Windows audio outputs, through the Core Audio COM API."""

from __future__ import annotations

import ctypes as C
import uuid
from contextlib import contextmanager
from ctypes import wintypes as W

from .base import Waiting

ole32 = C.WinDLL("ole32")
ole32.CoTaskMemFree.argtypes = [C.c_void_p]
ole32.CoCreateInstance.argtypes = [C.c_void_p, C.c_void_p, W.DWORD, C.c_void_p, C.c_void_p]

NOT_FOUND = -2147023728  # HRESULT for ERROR_NOT_FOUND
ACTIVE = 1


def _guid(text: str):
    return (C.c_ubyte * 16)(*uuid.UUID(text).bytes_le)


CLSID_ENUMERATOR = _guid("bcde0395-e52f-467c-8e3d-c4579291692e")
IID_ENUMERATOR = _guid("a95664d2-9614-4f35-a746-de8db63617e6")
IID_VOLUME = _guid("5cdf2c82-841e-4546-9722-0cf74078229a")


def _call(this, index: int, *arguments, types=()) -> int:
    """Call a COM method by its place in the interface's method table."""
    table = C.cast(this, C.POINTER(C.POINTER(C.c_void_p))).contents
    return C.WINFUNCTYPE(C.c_long, C.c_void_p, *types)(table[index])(this, *arguments)


def _check(result: int) -> None:
    if result < 0:
        raise OSError(f"Windows audio error 0x{result & 0xFFFFFFFF:08X}")


@contextmanager
def _released(pointer: C.c_void_p):
    try:
        yield pointer
    finally:
        if pointer:
            _call(pointer, 2)


@contextmanager
def _enumerator():
    started = ole32.CoInitializeEx(None, 0) >= 0
    try:
        out = C.c_void_p()
        _check(ole32.CoCreateInstance(CLSID_ENUMERATOR, None, 23, IID_ENUMERATOR, C.byref(out)))
        with _released(out):
            yield out
    finally:
        if started:
            ole32.CoUninitialize()


@contextmanager
def _volume(device):
    out = C.c_void_p()
    _check(_call(device, 3, IID_VOLUME, 23, None, C.byref(out), types=(C.c_void_p, W.DWORD, C.c_void_p, C.c_void_p)))
    with _released(out):
        yield out


def _muted(volume) -> bool:
    value = W.BOOL()
    _check(_call(volume, 15, C.byref(value), types=(C.c_void_p,)))
    return bool(value.value)


def unmuted_output() -> "str | None":
    """The id of the default output if it is not muted, else None."""
    with _enumerator() as enumerator:
        device = C.c_void_p()
        result = _call(enumerator, 4, 0, 1, C.byref(device), types=(C.c_int, C.c_int, C.c_void_p))
        if result == NOT_FOUND:
            return None
        _check(result)
        with _released(device):
            with _volume(device) as volume:
                if _muted(volume):
                    return None
            text = C.c_void_p()
            _check(_call(device, 5, C.byref(text), types=(C.c_void_p,)))
            try:
                return C.wstring_at(text.value)
            finally:
                ole32.CoTaskMemFree(text)


def set_mute(device_id: str, mute: bool) -> None:
    with _enumerator() as enumerator:
        device, state = C.c_void_p(), W.DWORD()
        result = _call(enumerator, 5, device_id, C.byref(device), types=(W.LPCWSTR, C.c_void_p))
        if result == NOT_FOUND:
            raise Waiting("the output is not connected")
        _check(result)
        with _released(device):
            _check(_call(device, 6, C.byref(state), types=(C.c_void_p,)))
            if state.value != ACTIVE:
                raise Waiting("the output is not connected")
            with _volume(device) as volume:
                if _muted(volume) != mute:
                    _check(_call(volume, 14, mute, None, types=(W.BOOL, C.c_void_p)))
