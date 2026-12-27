"""Lists startup apps and switches them on or off the way Task Manager does."""
from __future__ import annotations

import os
import struct
import time
import winreg
from dataclasses import dataclass

from . import winapi

CV = r"Software\Microsoft\Windows\CurrentVersion"
APPROVED = CV + r"\Explorer\StartupApproved"
STORE = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\SystemAppData"
HKCU, HKLM = winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE

# source id -> (registry root, Run key or known folder, StartupApproved list, registry view)
SOURCES = {
    "user_run": (HKCU, CV + r"\Run", "Run", 0),
    "machine_run": (HKLM, CV + r"\Run", "Run", winreg.KEY_WOW64_64KEY),
    "machine_run32": (HKLM, CV + r"\Run", "Run32", winreg.KEY_WOW64_32KEY),
    "user_folder": (HKCU, "startup", "StartupFolder", 0),
    "machine_folder": (HKLM, "common_startup", "StartupFolder", 0),
}
SECURITY_WORDS = ("security", "defender", "antivirus", "trend micro", "pccnt", "vpn", "anyconnect", "crowdstrike", "sophos", "mcafee", "symantec")


@dataclass
class StartupItem:
    source: str
    name: str
    command: str
    enabled: bool
    changeable: bool = True

    @property
    def needs_admin(self) -> bool:
        return self.source.startswith("machine_")

    @property
    def security(self) -> bool:
        return any(w in f"{self.name} {self.command}".lower() for w in SECURITY_WORDS)

    @property
    def scope(self) -> str:
        return "All users" if self.needs_admin else "You"


def _approved(root, listing: str, name: str) -> bool:
    try:
        with winreg.OpenKey(root, f"{APPROVED}\\{listing}", 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            data = winreg.QueryValueEx(k, name)[0]
            return not (data and data[0] & 1)
    except (OSError, TypeError):
        return True


def _write_approved(root, listing: str, name: str, enabled: bool) -> None:
    filetime = int((time.time() + 11644473600) * 10_000_000)
    data = struct.pack("<IQ", 2, 0) if enabled else struct.pack("<IQ", 3, filetime)
    with winreg.CreateKeyEx(root, f"{APPROVED}\\{listing}", 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as k:
        winreg.SetValueEx(k, name, 0, winreg.REG_BINARY, data)


def _names(source: str) -> list[tuple[str, str]]:
    root, place, _, view = SOURCES[source]
    if source.endswith("_folder"):
        folder = winapi.known_folder(place)
        try:
            return [(e.name, e.path) for e in os.scandir(folder) if e.name.lower() != "desktop.ini"]
        except OSError:
            return []
    out = []
    try:
        with winreg.OpenKey(root, place, 0, winreg.KEY_READ | view) as k:
            for i in range(winreg.QueryInfoKey(k)[1]):
                name, value, _ = winreg.EnumValue(k, i)
                if name:
                    out.append((name, str(value)))
    except OSError:
        pass
    return out


def _store_tasks() -> list[StartupItem]:
    out = []
    try:
        base = winreg.OpenKey(HKCU, STORE)
    except OSError:
        return out
    with base:
        for i in range(winreg.QueryInfoKey(base)[0]):
            package = winreg.EnumKey(base, i)
            with winreg.OpenKey(base, package) as pk:
                for j in range(winreg.QueryInfoKey(pk)[0]):
                    task = winreg.EnumKey(pk, j)
                    try:
                        with winreg.OpenKey(pk, task) as tk:
                            state = winreg.QueryValueEx(tk, "State")[0]
                            winreg.QueryValueEx(tk, "UserEnabledStartupOnce")
                    except OSError:
                        continue
                    # 0 off, 1 turned off by the user, 2 on, 3 and 4 set by company policy
                    out.append(StartupItem("store", f"{package.split('_')[0]} ({task})", f"{package}\\{task}",
                                           state in (2, 4), state in (0, 1, 2)))
    return out


def list_items() -> list[StartupItem]:
    items = [StartupItem(source, name, command, _approved(spec[0], spec[2], name))
             for source, spec in SOURCES.items() for name, command in _names(source)]
    return sorted(items + _store_tasks(), key=lambda i: (not i.enabled, i.name.lower()))


def set_enabled(item: StartupItem, enabled: bool) -> None:
    """Change one entry. Machine-wide entries go through the admin helper."""
    if item.needs_admin:
        from .cleaning import run_admin_tasks
        task = f"startup|{item.source}|{'on' if enabled else 'off'}|{item.name}"
        status, _, message = run_admin_tasks([task])[task]
        if status != "done":
            raise OSError(message)
    elif item.source == "store":
        with winreg.OpenKey(HKCU, f"{STORE}\\{item.command}", 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "State", 0, winreg.REG_DWORD, 2 if enabled else 1)
    else:
        root, _, listing, _ = SOURCES[item.source]
        _write_approved(root, listing, item.name, enabled)


def apply_machine_change(source: str, name: str, enabled: bool) -> None:
    """Runs inside the admin helper. Only accepts entries that really exist."""
    if not source.startswith("machine_") or name not in {n for n, _ in _names(source)}:
        raise OSError("That startup entry no longer exists.")
    root, _, listing, _ = SOURCES[source]
    _write_approved(root, listing, name, enabled)
