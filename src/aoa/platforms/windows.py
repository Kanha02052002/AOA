"""Windows: power requests, power plan settings, Core Audio and processes,
all through ctypes and all without administrator rights."""

from __future__ import annotations

import ctypes as C
import os
import subprocess
import threading
import time
import uuid
from ctypes import wintypes as W
from xml.sax.saxutils import escape

from ..rules import Battery
from ..store import write_bytes
from . import winaudio
from .base import Hold, Platform, Refused, command, freezable

kernel32 = C.WinDLL("kernel32", use_last_error=True)
powrprof = C.WinDLL("powrprof", use_last_error=True)
user32 = C.WinDLL("user32", use_last_error=True)
advapi32 = C.WinDLL("advapi32", use_last_error=True)
ntdll = C.WinDLL("ntdll")

NO_WINDOW = 0x08000000
FILE_NOT_FOUND = 2

SUB_BUTTONS = "4f971e89-eebd-4455-a8de-9e59040e7347"
LID_ACTION = "5ca83367-6e45-459f-a27b-476b1d01c936"
SUB_SAVER = "de830923-a562-41af-a086-e3a2c6bad2da"
SAVER_THRESHOLD = "e69653ca-cf7f-4f05-aa73-cb833fa90ad4"
LID_SWITCH = "ba3e0f4d-b817-4094-a2d1-d56379e6a0f3"
LID_DO_NOTHING, LID_HIBERNATE = 0, 2

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


class GUID(C.Structure):
    _fields_ = [("bytes", C.c_ubyte * 16)]


def guid(text: str) -> GUID:
    return GUID((C.c_ubyte * 16)(*uuid.UUID(text).bytes_le))


def signature(function, result, *arguments):
    function.restype, function.argtypes = result, arguments
    return function


for _name in ("PowerReadACValueIndex", "PowerReadDCValueIndex"):
    signature(getattr(powrprof, _name), W.DWORD, W.HKEY, C.POINTER(GUID), C.POINTER(GUID), C.POINTER(GUID), C.POINTER(W.DWORD))
for _name in ("PowerWriteACValueIndex", "PowerWriteDCValueIndex"):
    signature(getattr(powrprof, _name), W.DWORD, W.HKEY, C.POINTER(GUID), C.POINTER(GUID), C.POINTER(GUID), W.DWORD)
signature(powrprof.PowerGetActiveScheme, W.DWORD, W.HKEY, C.POINTER(C.POINTER(GUID)))
signature(powrprof.PowerSetActiveScheme, W.DWORD, W.HKEY, C.POINTER(GUID))
signature(powrprof.SetSuspendState, W.BOOLEAN, W.BOOLEAN, W.BOOLEAN, W.BOOLEAN)
signature(powrprof.CallNtPowerInformation, C.c_long, C.c_int, C.c_void_p, W.ULONG, C.c_void_p, W.ULONG)
signature(powrprof.PowerSettingRegisterNotification, W.DWORD, C.POINTER(GUID), W.DWORD, C.c_void_p, C.POINTER(C.c_void_p))
signature(powrprof.PowerSettingUnregisterNotification, W.DWORD, C.c_void_p)
signature(kernel32.PowerCreateRequest, W.HANDLE, C.c_void_p)
signature(kernel32.PowerSetRequest, W.BOOL, W.HANDLE, C.c_int)
signature(kernel32.CloseHandle, W.BOOL, W.HANDLE)
signature(kernel32.LocalFree, C.c_void_p, C.c_void_p)
signature(kernel32.OpenProcess, W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
signature(kernel32.GetProcessTimes, W.BOOL, W.HANDLE, *[C.POINTER(W.FILETIME)] * 4)
signature(kernel32.CreateToolhelp32Snapshot, W.HANDLE, W.DWORD, W.DWORD)
signature(kernel32.GetCurrentProcess, W.HANDLE)
signature(kernel32.ProcessIdToSessionId, W.BOOL, W.DWORD, C.POINTER(W.DWORD))
signature(ntdll.NtSuspendProcess, C.c_long, W.HANDLE)
signature(ntdll.NtResumeProcess, C.c_long, W.HANDLE)
signature(advapi32.OpenProcessToken, W.BOOL, W.HANDLE, W.DWORD, C.POINTER(W.HANDLE))
signature(advapi32.LookupPrivilegeValueW, W.BOOL, W.LPCWSTR, W.LPCWSTR, C.c_void_p)
signature(advapi32.AdjustTokenPrivileges, W.BOOL, W.HANDLE, W.BOOL, C.c_void_p, W.DWORD, C.c_void_p, C.c_void_p)
signature(advapi32.GetTokenInformation, W.BOOL, W.HANDLE, C.c_int, C.c_void_p, W.DWORD, C.POINTER(W.DWORD))
signature(advapi32.ConvertSidToStringSidW, W.BOOL, C.c_void_p, C.POINTER(C.c_void_p))
signature(user32.PostMessageW, W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


def failed(what: str, code: "int | None" = None) -> Refused:
    code = C.get_last_error() if code is None else code
    return Refused(f"{what}: {C.FormatError(code).strip()} ({code})")


# Power plan settings


def active_scheme() -> str:
    pointer = C.POINTER(GUID)()
    code = powrprof.PowerGetActiveScheme(None, C.byref(pointer))
    if code:
        raise failed("the active power plan could not be read", code)
    text = str(uuid.UUID(bytes_le=bytes(pointer.contents.bytes)))
    kernel32.LocalFree(pointer)
    return text


def read_setting(scheme: str, subgroup: str, setting: str, source: str) -> "int | None":
    """`source` is AC or DC. None when the plan or the setting is gone."""
    value = W.DWORD()
    read = getattr(powrprof, f"PowerRead{source}ValueIndex")
    code = read(None, C.byref(guid(scheme)), C.byref(guid(subgroup)), C.byref(guid(setting)), C.byref(value))
    if code == FILE_NOT_FOUND:
        return None
    if code:
        raise failed("a power plan setting could not be read", code)
    return value.value


def write_setting(scheme: str, subgroup: str, setting: str, source: str, value: int) -> None:
    write = getattr(powrprof, f"PowerWrite{source}ValueIndex")
    code = write(None, C.byref(guid(scheme)), C.byref(guid(subgroup)), C.byref(guid(setting)), value)
    if code:
        raise failed("a power plan setting could not be changed", code)
    if active_scheme() == scheme:
        # A changed value only takes effect when its plan is activated again.
        code = powrprof.PowerSetActiveScheme(None, C.byref(guid(scheme)))
        if code:
            raise failed("the power plan could not be applied", code)


def setting_entry(role: str, label: str, scheme: str, subgroup: str, setting: str, source: str, previous: int, value: int) -> dict:
    return {
        "key": f"power:{scheme}:{setting}:{source}",
        "kind": "power-setting",
        "role": role,
        "label": label,
        "scheme": scheme,
        "subgroup": subgroup,
        "setting": setting,
        "source": source,
        "previous": previous,
        "value": value,
    }


# Power requests


class _Reason(C.Structure):
    # REASON_CONTEXT, with room for the larger arm of its union.
    _fields_ = [("version", W.ULONG), ("flags", W.DWORD), ("text", W.LPCWSTR), ("rest", C.c_byte * 16)]


class PowerRequest(Hold):
    DISPLAY, SYSTEM, _, EXECUTION = range(4)

    def __init__(self, keep_screen_on: bool):
        self.handle = kernel32.PowerCreateRequest(C.byref(_Reason(0, 1, "AoA keep-awake session")))
        if self.handle in (None, W.HANDLE(-1).value):
            self.handle = None
            raise failed("Windows refused the power request")
        for kind in (self.SYSTEM, self.EXECUTION) + ((self.DISPLAY,) if keep_screen_on else ()):
            if not kernel32.PowerSetRequest(self.handle, kind):
                error = failed("Windows refused the power request")
                self.release()
                raise error

    def alive(self) -> bool:
        return self.handle is not None

    def release(self) -> None:
        if self.handle is not None:
            kernel32.CloseHandle(self.handle)  # Ends every request made on it.
            self.handle = None


# Processes


class _ProcessEntry(C.Structure):
    _fields_ = [
        ("size", W.DWORD), ("usage", W.DWORD), ("pid", W.DWORD), ("heap", C.c_size_t), ("module", W.DWORD),
        ("threads", W.DWORD), ("parent", W.DWORD), ("priority", W.LONG), ("flags", W.DWORD), ("exe", W.WCHAR * 260),
    ]  # fmt: skip


signature(kernel32.Process32FirstW, W.BOOL, W.HANDLE, C.POINTER(_ProcessEntry))
signature(kernel32.Process32NextW, W.BOOL, W.HANDLE, C.POINTER(_ProcessEntry))

QUERY_LIMITED, SUSPEND_RESUME = 0x1000, 0x0800


def processes():
    """(pid, executable name) for every process."""
    snapshot = kernel32.CreateToolhelp32Snapshot(2, 0)
    if snapshot == W.HANDLE(-1).value:
        raise failed("the process list could not be read")
    try:
        entry = _ProcessEntry(size=C.sizeof(_ProcessEntry))
        more = kernel32.Process32FirstW(snapshot, C.byref(entry))
        while more:
            yield entry.pid, entry.exe
            more = kernel32.Process32NextW(snapshot, C.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)


def windows_session(pid: int) -> "int | None":
    value = W.DWORD()
    return value.value if kernel32.ProcessIdToSessionId(pid, C.byref(value)) else None


class OpenedProcess:
    """A handle pins the process, so once the start time matches, the pid
    cannot be reused underneath us."""

    def __init__(self, pid: int):
        self.handle = kernel32.OpenProcess(QUERY_LIMITED | SUSPEND_RESUME, False, pid)
        if not self.handle:
            raise failed(f"process {pid} could not be opened")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        kernel32.CloseHandle(self.handle)

    def running(self) -> bool:
        return self._times()[1] == 0

    def started(self) -> int:
        return self._times()[0]

    def _times(self) -> "tuple[int, int]":
        times = [W.FILETIME() for _ in range(4)]
        if not kernel32.GetProcessTimes(self.handle, *[C.byref(t) for t in times]):
            raise failed("a process start time could not be read")
        return tuple((t.dwHighDateTime << 32) | t.dwLowDateTime for t in times[:2])


# Lid and displays

_Callback = C.WINFUNCTYPE(W.ULONG, C.c_void_p, W.ULONG, C.c_void_p)


class _Subscribe(C.Structure):
    _fields_ = [("callback", _Callback), ("context", C.c_void_p)]


class _PowerSetting(C.Structure):
    _fields_ = [("setting", GUID), ("length", W.DWORD), ("data", W.DWORD)]


class LidWatch:
    """Windows reports the current state right after registering, then each
    change, on a thread of its own."""

    def __init__(self, callback):
        def received(_context, kind, data):
            if kind == 0x8013 and data:  # PBT_POWERSETTINGCHANGE
                callback(C.cast(data, C.POINTER(_PowerSetting)).contents.data == 0)
            return 0

        self._keep = _Subscribe(_Callback(received), None)
        self.handle = C.c_void_p()
        code = powrprof.PowerSettingRegisterNotification(C.byref(guid(LID_SWITCH)), 2, C.byref(self._keep), C.byref(self.handle))
        if code:
            raise failed("the lid switch could not be watched", code)

    def close(self) -> None:
        if self.handle:
            powrprof.PowerSettingUnregisterNotification(self.handle)
            self.handle = None


# Outputs built into the machine: LVDS, embedded DisplayPort, embedded UDI, internal.
INTERNAL_OUTPUTS = {6, 11, 13, 0x80000000}
PATH_SIZE, PATH_OUTPUT_OFFSET, MODE_SIZE = 72, 36, 64


def active_outputs() -> "list[int]":
    paths, modes = W.UINT(), W.UINT()
    if user32.GetDisplayConfigBufferSizes(2, C.byref(paths), C.byref(modes)):
        return []
    path_data = C.create_string_buffer(PATH_SIZE * max(paths.value, 1))
    mode_data = C.create_string_buffer(MODE_SIZE * max(modes.value, 1))
    if user32.QueryDisplayConfig(2, C.byref(paths), path_data, C.byref(modes), mode_data, None):
        return []
    return [int.from_bytes(path_data.raw[i * PATH_SIZE + PATH_OUTPUT_OFFSET :][:4], "little") for i in range(paths.value)]


def capabilities() -> dict:
    raw = C.create_string_buffer(76)
    if powrprof.CallNtPowerInformation(4, None, 0, raw, 76):
        return {"lid": False, "s3": False, "modern_standby": False}
    return {"lid": raw.raw[2] != 0, "s3": raw.raw[5] != 0, "modern_standby": raw.raw[20] != 0}


class _PowerStatus(C.Structure):
    _fields_ = [("ac", C.c_ubyte), ("flag", C.c_ubyte), ("percent", C.c_ubyte), ("saver", C.c_ubyte), ("life", W.DWORD), ("full", W.DWORD)]


def current_sid() -> str:
    token, needed, text = W.HANDLE(), W.DWORD(), C.c_void_p()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 8, C.byref(token)):
        raise failed("the user could not be identified")
    try:
        advapi32.GetTokenInformation(token, 1, None, 0, C.byref(needed))
        buffer = C.create_string_buffer(needed.value)
        if not advapi32.GetTokenInformation(token, 1, buffer, needed, C.byref(needed)):
            raise failed("the user could not be identified")
        if not advapi32.ConvertSidToStringSidW(C.c_void_p.from_buffer(buffer).value, C.byref(text)):
            raise failed("the user could not be identified")
        try:
            return C.wstring_at(text.value)
        finally:
            kernel32.LocalFree(text)
    finally:
        kernel32.CloseHandle(token)


def run(arguments: "list[str]", what: str) -> str:
    try:
        done = subprocess.run(arguments, capture_output=True, text=True, errors="replace", timeout=30, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Refused(f"{what}: {error}") from None
    if done.returncode:
        raise Refused(f"{what}: {(done.stderr or done.stdout).strip() or done.returncode}")
    return done.stdout


def task_name(paths) -> str:
    return f"AoA Backstop {paths.tag}"


def task_xml(paths, sid: str, arguments: "list[str]", start: str) -> str:
    """Every minute, on battery too: by default Task Scheduler skips a task
    on battery, which is when a stuck lid setting matters most."""
    quoted = escape(subprocess.list2cmdline(arguments[1:]))
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Undoes what an AoA session changed if AoA stops unexpectedly. Present only during a session.</Description>
  </RegistrationInfo>
  <Triggers>
    <TimeTrigger>
      <Repetition><Interval>PT1M</Interval></Repetition>
      <StartBoundary>{start}</StartBoundary>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{sid}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <Hidden>true</Hidden>
    <ExecutionTimeLimit>PT5M</ExecutionTimeLimit>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(arguments[0])}</Command>
      <Arguments>{quoted}</Arguments>
    </Exec>
  </Actions>
</Task>
"""


class Windows(Platform):
    name = "Windows"
    backstop_required = True

    def __init__(self):
        self._watch: "LidWatch | None" = None

    # Staying awake

    def hold_awake(self, keep_screen_on: bool) -> Hold:
        return PowerRequest(keep_screen_on)

    def plan_awake(self) -> "list[dict]":
        scheme, entries = active_scheme(), []
        for source, when in (("AC", "plugged in"), ("DC", "on battery")):
            value = read_setting(scheme, SUB_BUTTONS, LID_ACTION, source)
            if value not in (None, LID_DO_NOTHING):
                label = f"lid close action ({when})"
                entries.append(setting_entry("awake", label, scheme, SUB_BUTTONS, LID_ACTION, source, value, LID_DO_NOTHING))
        return entries

    def awake_warnings(self, on_ac: bool) -> "list[str]":
        if capabilities()["modern_standby"] and not on_ac:
            return ["This computer uses Modern Standby. On battery, Windows can end the hold a few minutes after the screen turns off; plug in for long sessions."]
        return []

    # Low power mode: Energy Saver below 100%, so always while on battery.

    def plan_low_power(self) -> "list[dict]":
        scheme = active_scheme()
        value = read_setting(scheme, SUB_SAVER, SAVER_THRESHOLD, "DC")
        if value is None:
            raise Refused("this power plan has no Energy Saver setting")
        if value >= 100:
            return []
        return [setting_entry("low-power", "Energy Saver level", scheme, SUB_SAVER, SAVER_THRESHOLD, "DC", value, 100)]

    # Lid close

    def plan_mute(self) -> "list[dict]":
        device = winaudio.unmuted_output()
        if not device:
            return []
        return [{"key": f"mute:{device}", "kind": "mute", "role": "lid", "label": "audio mute", "device": device}]

    def plan_freeze(self, names: "list[str]") -> "list[dict]":
        wanted, entries, mine = freezable(names), [], windows_session(os.getpid())
        for pid, exe in processes():
            stem = exe.lower().removesuffix(".exe")
            if stem not in wanted or windows_session(pid) != mine:
                continue
            try:
                with OpenedProcess(pid) as process:
                    started = process.started()
            except Refused:
                continue  # It just exited, or it belongs to someone else.
            entries.append({"key": f"process:{pid}:{started}", "kind": "process", "role": "lid", "label": f"frozen {exe} ({pid})", "pid": pid, "started": started})
        return entries

    def lock_screen(self) -> None:
        if not user32.LockWorkStation():
            raise failed("Windows refused to lock the screen")

    # Journal entries

    def apply(self, entry: dict) -> None:
        if entry["kind"] == "power-setting":
            write_setting(*(entry[k] for k in ("scheme", "subgroup", "setting", "source", "value")))
        elif entry["kind"] == "mute":
            winaudio.set_mute(entry["device"], True)
        elif entry["kind"] == "process":
            with OpenedProcess(entry["pid"]) as process:
                if process.started() != entry["started"]:
                    raise Refused("the process has exited")
                if ntdll.NtSuspendProcess(process.handle) < 0:
                    raise Refused("Windows refused to suspend it")
        else:
            raise Refused(f"unknown change {entry['kind']!r}")

    def undo(self, entry: dict) -> None:
        if entry["kind"] == "power-setting":
            where = tuple(entry[k] for k in ("scheme", "subgroup", "setting", "source"))
            # Any other value is a choice someone made since; it stays.
            if read_setting(*where) == entry["value"]:
                write_setting(*where, entry["previous"])
        elif entry["kind"] == "mute":
            winaudio.set_mute(entry["device"], False)
        elif entry["kind"] == "process":
            self._resume(entry)
        else:
            raise Refused(f"unknown change {entry['kind']!r}")

    def _resume(self, entry: dict) -> None:
        if entry["pid"] not in {pid for pid, _ in processes()}:
            return
        with OpenedProcess(entry["pid"]) as process:
            # A resume of a process that is not suspended does nothing.
            if process.started() == entry["started"] and process.running() and ntdll.NtResumeProcess(process.handle) < 0:
                raise Refused("Windows refused to resume it")

    # Readings

    def battery(self) -> Battery:
        status = _PowerStatus()
        if not kernel32.GetSystemPowerStatus(C.byref(status)):
            return Battery(present=True, percent=None, on_ac=False)
        present = not status.flag & 128 or status.flag == 255
        return Battery(present, status.percent if present and status.percent <= 100 else None, status.ac != 0 or not present)

    def temperature(self) -> "float | None":
        """The hottest ACPI thermal zone, where the firmware publishes one."""
        pdh = C.WinDLL("pdh")
        query, counter, size, count = C.c_void_p(), C.c_void_p(), W.DWORD(), W.DWORD()
        if pdh.PdhOpenQueryW(None, None, C.byref(query)):
            return None
        try:
            if pdh.PdhAddEnglishCounterW(query, r"\Thermal Zone Information(*)\Temperature", None, C.byref(counter)):
                return None
            if pdh.PdhCollectQueryData(query):
                return None

            class Item(C.Structure):
                _fields_ = [("name", W.LPWSTR), ("status", W.DWORD), ("value", C.c_double)]

            pdh.PdhGetFormattedCounterArrayW(counter, 0x200, C.byref(size), C.byref(count), None)
            if not size.value:
                return None
            buffer = C.create_string_buffer(size.value)
            if pdh.PdhGetFormattedCounterArrayW(counter, 0x200, C.byref(size), C.byref(count), buffer):
                return None
            items = C.cast(buffer, C.POINTER(Item))
            readings = [items[i].value - 273.15 for i in range(count.value) if items[i].status <= 1]
            return max((r for r in readings if 0 < r < 130), default=None)
        finally:
            pdh.PdhCloseQuery(query)

    def lid_closed(self) -> "bool | None":
        if not capabilities()["lid"]:
            return None
        seen, answer = threading.Event(), []

        def received(closed):
            answer.append(closed)
            seen.set()

        try:
            watch = LidWatch(received)
        except Refused:
            return None
        seen.wait(2)
        watch.close()
        return answer[-1] if answer else None

    def external_display(self) -> bool:
        return any(output not in INTERNAL_OUTPUTS for output in active_outputs())

    def watch_lid(self, callback) -> None:
        if capabilities()["lid"]:
            self._watch = LidWatch(callback)

    def unwatch_lid(self) -> None:
        if self._watch:
            self._watch.close()
            self._watch = None

    # Ending with the lid closed

    def lid_should_sleep(self, entries: "list[dict]") -> bool:
        source = "AC" if self.battery().on_ac else "DC"
        return any(e.get("setting") == LID_ACTION and e["source"] == source and e["previous"] != LID_DO_NOTHING for e in entries)

    def suspend(self) -> None:
        if capabilities()["modern_standby"]:
            # Such a machine sleeps when its screen turns off.
            user32.PostMessageW(0xFFFF, 0x0112, 0xF170, 2)
            return
        self._enable_shutdown_privilege()
        hibernate = False
        try:
            source = "AC" if self.battery().on_ac else "DC"
            hibernate = read_setting(active_scheme(), SUB_BUTTONS, LID_ACTION, source) == LID_HIBERNATE
        except Refused:
            pass
        if not powrprof.SetSuspendState(hibernate, False, False):
            raise failed("Windows refused to sleep")

    @staticmethod
    def _enable_shutdown_privilege() -> None:
        class Privileges(C.Structure):
            _fields_ = [("count", W.DWORD), ("low", W.DWORD), ("high", W.LONG), ("attributes", W.DWORD)]

        token, wanted = W.HANDLE(), Privileges(count=1, attributes=2)
        if advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x28, C.byref(token)):
            if advapi32.LookupPrivilegeValueW(None, "SeShutdownPrivilege", C.byref(wanted, 4)):
                advapi32.AdjustTokenPrivileges(token, False, C.byref(wanted), 0, None, None)
            kernel32.CloseHandle(token)

    # Recovery and startup

    def arm_backstop(self, paths) -> None:
        start = time.strftime("%Y-%m-%dT%H:%M:%S")
        xml = task_xml(paths, current_sid(), command("backstop", "--home", str(paths.state)), start)
        file = paths.state / "backstop.xml"
        write_bytes(file, xml.encode("utf-16"))
        try:
            run(["schtasks", "/Create", "/TN", task_name(paths), "/XML", str(file), "/F"], "Task Scheduler refused the recovery task")
        finally:
            file.unlink(missing_ok=True)

    def disarm_backstop(self, paths) -> None:
        if self.backstop_armed(paths):
            run(["schtasks", "/Delete", "/TN", task_name(paths), "/F"], "the recovery task could not be removed")

    def backstop_armed(self, paths) -> bool:
        try:
            run(["schtasks", "/Query", "/TN", task_name(paths)], "")
            return True
        except Refused:
            return False

    def set_autostart(self, on: bool, command: "list[str]") -> None:
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            if on:
                winreg.SetValueEx(key, "AoA", 0, winreg.REG_SZ, subprocess.list2cmdline(command))
            else:
                try:
                    winreg.DeleteValue(key, "AoA")
                except FileNotFoundError:
                    pass

    def autostart(self) -> bool:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                return bool(winreg.QueryValueEx(key, "AoA")[0])
        except OSError:
            return False

    def doctor(self) -> "list[tuple[str, str]]":
        can, rows = capabilities(), []
        rows.append(("Sleep type", "Modern Standby (S0)" if can["modern_standby"] else "S3" if can["s3"] else "none reported"))
        try:
            scheme = active_scheme()
            names = {0: "do nothing", 1: "sleep", 2: "hibernate", 3: "shut down"}
            now = [names.get(read_setting(scheme, SUB_BUTTONS, LID_ACTION, s), "unknown") for s in ("AC", "DC")]
            rows.append(("Lid close", f"{now[0]} plugged in, {now[1]} on battery"))
            denied = powrprof.PowerSettingAccessCheck(0, C.byref(guid(LID_ACTION)))
            rows.append(("Lid override", "blocked by group policy" if denied else "allowed"))
            saver = read_setting(scheme, SUB_SAVER, SAVER_THRESHOLD, "DC")
            rows.append(("Energy Saver", "not available" if saver is None else f"on below {saver}%"))
        except Refused as error:
            rows.append(("Power plan", str(error)))
        try:
            rows.append(("Audio", "ready" if winaudio.unmuted_output() else "no output, or already muted"))
        except OSError as error:
            rows.append(("Audio", str(error)))
        return rows
