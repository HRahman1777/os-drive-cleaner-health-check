"""Thin ctypes wrappers around the Windows calls the app needs."""
from __future__ import annotations

import ctypes
import os
import subprocess
import uuid
import winreg
from ctypes import wintypes as wt

shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32")
version = ctypes.WinDLL("version")
ntdll = ctypes.WinDLL("ntdll")

FOLDERS = {
    "local": "F1B32785-6FBA-4FCF-9D55-7B8E7F157091",
    "roaming": "3EB685DB-65F9-4CF6-A03A-E3EF65729F3D",
    "locallow": "A520A1A4-1780-4FF6-BD18-167343C5AF16",
    "programdata": "62AB5D82-FDC1-4DC3-A9DD-070D1D495D97",
    "windows": "F38BF404-1D43-42F2-9305-67DE0B28FC23",
    "startup": "B97D20BB-F46A-4C97-BA10-5E3608430854",
    "common_startup": "82A5EA35-D9CD-47C5-9629-E15D2F714E6E",
}


def known_folder(name: str) -> str:
    guid = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(FOLDERS[name]).bytes_le)
    out = ctypes.c_wchar_p()
    hr = shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out))
    if hr != 0:
        raise OSError(f"Windows did not return the {name} folder ({hr:#x})")
    path = out.value
    ole32.CoTaskMemFree(out)
    return path


def is_admin() -> bool:
    return bool(shell32.IsUserAnAdmin())


# ---------------------------------------------------------------- Recycle Bin

class SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]


class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wt.HWND), ("wFunc", wt.UINT), ("pFrom", ctypes.c_void_p), ("pTo", ctypes.c_void_p),
        ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wt.BOOL),
        ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wt.LPCWSTR),
    ]


def recycle_bin_info(drive_root: str) -> tuple[int, int]:
    """(bytes, items) in the current user's Recycle Bin on one drive."""
    info = SHQUERYRBINFO(cbSize=ctypes.sizeof(SHQUERYRBINFO))
    hr = shell32.SHQueryRecycleBinW(ctypes.c_wchar_p(drive_root), ctypes.byref(info))
    if hr != 0:
        return 0, 0
    return info.i64Size, info.i64NumItems


def empty_recycle_bin(drive_root: str) -> None:
    # 7 = no confirmation, no progress window, no sound (the app confirms first)
    hr = shell32.SHEmptyRecycleBinW(None, ctypes.c_wchar_p(drive_root), 7)
    if hr != 0:
        raise OSError(f"Windows could not empty the Recycle Bin ({hr & 0xFFFFFFFF:#x})")


def recycle_bin_limits(drive_root: str) -> tuple[int | None, bool]:
    """(capacity in bytes or None if unknown, True if the bin is switched off)."""
    buf = ctypes.create_unicode_buffer(64)
    if not kernel32.GetVolumeNameForVolumeMountPointW(ctypes.c_wchar_p(drive_root), buf, 64):
        return None, False
    guid = buf.value[buf.value.find("{"):buf.value.find("}") + 1]
    key = rf"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume\{guid}"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            capacity = winreg.QueryValueEx(k, "MaxCapacity")[0] * 1024 * 1024
            try:
                off = bool(winreg.QueryValueEx(k, "NukeOnDelete")[0])
            except OSError:
                off = False
            return capacity, off
    except OSError:
        return None, False


def move_to_recycle_bin(path: str) -> None:
    ole32.CoInitialize(None)
    try:
        source = ctypes.create_unicode_buffer(path + "\0")  # list ends with two NULs
        op = SHFILEOPSTRUCTW()
        op.wFunc = 3  # FO_DELETE
        op.pFrom = ctypes.addressof(source)
        # SILENT | NOCONFIRMATION | ALLOWUNDO | NOERRORUI | WANTNUKEWARNING
        op.fFlags = 0x0004 | 0x0010 | 0x0040 | 0x0400 | 0x4000
        code = shell32.SHFileOperationW(ctypes.byref(op))
        if code or op.fAnyOperationsAborted:
            raise OSError(f"Windows could not move it to the Recycle Bin (code {code:#x})")
    finally:
        ole32.CoUninitialize()


kernel32.CreateFileW.restype = ctypes.c_void_p
kernel32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]


def is_loaded(path: str) -> bool:
    """True if a program is running from this file. Windows refuses write access to such files."""
    handle = kernel32.CreateFileW(path, 0x40000000, 7, None, 3, 0, None)  # opens only, writes nothing
    if handle == ctypes.c_void_p(-1).value:
        return ctypes.get_last_error() == 32
    kernel32.CloseHandle(wt.HANDLE(handle))
    return False


# ------------------------------------------------------------------ Elevation

class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wt.HWND), ("lpVerb", wt.LPCWSTR),
        ("lpFile", wt.LPCWSTR), ("lpParameters", wt.LPCWSTR), ("lpDirectory", wt.LPCWSTR),
        ("nShow", ctypes.c_int), ("hInstApp", wt.HINSTANCE), ("lpIDList", ctypes.c_void_p),
        ("lpClass", wt.LPCWSTR), ("hkeyClass", wt.HKEY), ("dwHotKey", wt.DWORD),
        ("hIcon", wt.HANDLE), ("hProcess", wt.HANDLE),
    ]


class ElevationDeclined(Exception):
    pass


def run_as_admin(exe: str, args: list[str], cwd: str, wait: bool = True) -> int | None:
    """Start a program with the Windows admin prompt. Returns its exit code if waited for."""
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"  # lets the packaged .exe start a second copy of itself
    info = SHELLEXECUTEINFOW(cbSize=ctypes.sizeof(SHELLEXECUTEINFOW))
    info.fMask = 0x40 | 0x100  # keep the process handle, start before returning
    info.lpVerb, info.lpFile = "runas", exe
    info.lpParameters = subprocess.list2cmdline(args)
    info.lpDirectory, info.nShow = cwd, 1
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        err = ctypes.get_last_error()
        if err == 1223:
            raise ElevationDeclined("The administrator prompt was declined.")
        raise ctypes.WinError(err)
    try:
        if not wait:
            return None
        kernel32.WaitForSingleObject(wt.HANDLE(info.hProcess), 0xFFFFFFFF)
        code = wt.DWORD()
        kernel32.GetExitCodeProcess(wt.HANDLE(info.hProcess), ctypes.byref(code))
        return code.value
    finally:
        kernel32.CloseHandle(wt.HANDLE(info.hProcess))


# ------------------------------------------------------------------ Processes

class _UNICODE_STRING(ctypes.Structure):
    _fields_ = [("Length", ctypes.c_ushort), ("MaximumLength", ctypes.c_ushort), ("Buffer", ctypes.c_void_p)]


class _SPI(ctypes.Structure):  # start of SYSTEM_PROCESS_INFORMATION
    _fields_ = [
        ("NextEntryOffset", ctypes.c_ulong), ("NumberOfThreads", ctypes.c_ulong),
        ("WorkingSetPrivateSize", ctypes.c_longlong), ("HardFaultCount", ctypes.c_ulong),
        ("Threads2", ctypes.c_ulong), ("CycleTime", ctypes.c_ulonglong),
        ("CreateTime", ctypes.c_longlong), ("UserTime", ctypes.c_longlong),
        ("KernelTime", ctypes.c_longlong), ("ImageName", _UNICODE_STRING),
        ("BasePriority", ctypes.c_long), ("UniqueProcessId", ctypes.c_void_p),
    ]


def private_memory_by_pid() -> dict[int, int]:
    """Private working set per process: the number Task Manager shows as Memory."""
    size = 1 << 20
    while True:
        buf = ctypes.create_string_buffer(size)
        needed = ctypes.c_ulong()
        status = ntdll.NtQuerySystemInformation(5, buf, size, ctypes.byref(needed)) & 0xFFFFFFFF
        if status == 0xC0000004:
            size = needed.value + (1 << 18)
            continue
        if status:
            raise OSError(f"Windows did not return process memory ({status:#x})")
        break
    out, offset = {}, 0
    while True:
        entry = _SPI.from_buffer(buf, offset)
        out[entry.UniqueProcessId or 0] = entry.WorkingSetPrivateSize
        if not entry.NextEntryOffset:
            return out
        offset += entry.NextEntryOffset


_EnumProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


def windows_of(pids: set[int]) -> list[int]:
    found: list[int] = []

    def visit(hwnd, _):
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(pid))
        if pid.value in pids and user32.IsWindowVisible(wt.HWND(hwnd)):
            found.append(hwnd)
        return True

    user32.EnumWindows(_EnumProc(visit), 0)
    return found


def ask_window_to_close(hwnd: int) -> None:
    user32.PostMessageW(wt.HWND(hwnd), 0x0010, 0, 0)  # WM_CLOSE


def file_description(path: str) -> str:
    """The friendly program name stored in an .exe, or an empty string."""
    size = version.GetFileVersionInfoSizeW(ctypes.c_wchar_p(path), None)
    if not size:
        return ""
    buf = ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(ctypes.c_wchar_p(path), 0, size, buf):
        return ""
    ptr, length = ctypes.c_void_p(), wt.UINT()
    query = version.VerQueryValueW
    if not query(buf, ctypes.c_wchar_p(r"\VarFileInfo\Translation"), ctypes.byref(ptr), ctypes.byref(length)) or length.value < 4:
        return ""
    lang, code = (ctypes.c_ushort * 2).from_address(ptr.value)
    if not query(buf, ctypes.c_wchar_p(rf"\StringFileInfo\{lang:04x}{code:04x}\FileDescription"),
                 ctypes.byref(ptr), ctypes.byref(length)) or not length.value:
        return ""
    return ctypes.wstring_at(ptr.value).strip()


def show_in_explorer(path: str) -> None:
    explorer = os.path.join(known_folder("windows"), "explorer.exe")
    if os.path.isdir(path):
        subprocess.Popen([explorer, path])
    else:
        subprocess.Popen(f'"{explorer}" /select,"{path}"')
