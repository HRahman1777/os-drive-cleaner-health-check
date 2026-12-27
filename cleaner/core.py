"""Shared types, folder locations, the safety rules and the log."""
from __future__ import annotations

import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime

from . import winapi

APP_NAME = "Jhokjhoke"
BANGLA_NAME = "ঝকঝকে"
OLD_NAME = "C Drive Cleaner"      # until version 1.0.0
RECENT_SECONDS = 24 * 3600

SAFE, CHECK, GUESS = "Safe to clear", "Check first", "Guess"

DELETE, RECYCLE, EMPTY_BIN, ADMIN = "delete", "recycle", "empty_bin", "admin"


class Blocked(Exception):
    """A safety rule refused the action."""


@dataclass
class Item:
    group: str
    name: str
    action: str
    path: str = ""
    size: int | None = 0
    partial: bool = False          # some of it could not be read, so size is a minimum
    advice: str = SAFE
    note: str = ""
    task: str = ""                 # admin task id, when action is ADMIN
    close_first: tuple[str, ...] = ()
    modified: float = 0.0

    @property
    def recommended(self) -> bool:
        return self.advice == SAFE

    @property
    def undoable(self) -> bool:
        return self.action == RECYCLE


@dataclass
class Result:
    item: Item
    status: str                    # done, partly, skipped, failed
    freed: int = 0
    message: str = ""


def human(size: int | None) -> str:
    if size is None:
        return "Unknown"
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit in ("B", "KB") else f"{value:.1f} {unit}"
        value /= 1024
    return ""


@dataclass
class Locations:
    """Every folder the app works in. Tests point these at a dummy tree."""
    local: str
    roaming: str
    locallow: str
    programdata: str
    windows: str
    drive: str                     # such as C:\
    app_temp: str = field(default_factory=lambda: getattr(sys, "_MEIPASS", ""))

    @classmethod
    def real(cls) -> "Locations":
        windows = winapi.known_folder("windows")
        return cls(*(winapi.known_folder(n) for n in ("local", "roaming", "locallow", "programdata")),
                   windows, os.path.splitdrive(windows)[0] + "\\")

    @property
    def temp(self) -> str:
        return os.path.join(self.local, "Temp")

    @property
    def leftover_roots(self) -> list[str]:
        return [self.local, self.roaming, self.locallow, self.programdata]


# ---------------------------------------------------------------- Safety rules

# Folders under AppData and ProgramData that belong to Windows or are shared by
# many programs. They are never listed as leftovers and never removed.
PROTECTED_NAMES = {n.lower() for n in """
Microsoft|Microsoft Help|Microsoft SDKs|Microsoft OneDrive|Microsoft Visual Studio|Windows|Packages|Package Cache|Temp|
Programs|Publishers|VirtualStore|ConnectedDevicesPlatform|Comms|D3DSCache|PeerDistRepub|PlaceholderTileLogoFolder|
IdentityNexusIntegration|.IdentityService|CrashDumps|Diagnostics|ElevatedDiagnostics|Deployment|Apps|OneDrive|
Application Data|History|Temporary Internet Files|Desktop|Documents|Templates|Start Menu|Favorites|CrossDevice|
SoftwareDistribution|ssh|USOPrivate|USOShared|Whesvc|WindowsHolographicDevices|Windows App Certification Kit|
regid.1991-06.com.microsoft|Identities|Network|NVIDIA|NVIDIA Corporation|Intel|AMD|Realtek|Dell|HP|Lenovo|ASUS|
ServiceHub|SourceServer|Visual Studio Setup|DataRecommendation|DataRecommendations|cache|webviewdata|Downloaded Installations|
Credentials|Protect|Crypto|Vault|Python|Jhokjhoke|C Drive Cleaner
""".replace("\n", "").split("|") if n}


def is_link(path: str) -> bool:
    return os.path.islink(path) or os.path.isjunction(path)


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def is_inside(path: str, root: str) -> bool:
    """True when path is strictly below root."""
    path, root = _norm(path), _norm(root).rstrip("\\")
    return path.startswith(root + "\\")


def cache_roots(loc: Locations) -> list[str]:
    from . import junk
    return [path for path, *_ in junk.cache_folders(loc)]


def check_allowed(item: Item, loc: Locations) -> None:
    """Refuse anything outside the short list of places the app may touch."""
    if item.action in (EMPTY_BIN, ADMIN):
        return
    path = item.path
    if not path or not os.path.isabs(path) or ".." in re.split(r"[\\/]", path):
        raise Blocked("The path is not a plain full path.")
    if _norm(os.path.realpath(path)) != _norm(os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))):
        raise Blocked("This is a link to another place.")
    if any(_norm(path) == _norm(r) or is_inside(r, path) for r in loc.leftover_roots + [loc.temp, loc.windows]):
        raise Blocked("This folder holds data for Windows or other apps.")

    if item.action == DELETE:
        if loc.app_temp and (_norm(path) == _norm(loc.app_temp) or is_inside(loc.app_temp, path) or is_inside(path, loc.app_temp)):
            raise Blocked("This app is running from there.")
        roots_ok = _norm(os.path.dirname(path)) in (_norm(loc.temp), _norm(os.path.join(loc.local, "CrashDumps")))
        if roots_ok or _norm(path) in {_norm(p) for p in cache_roots(loc)}:
            if _norm(os.path.realpath(path)) != _norm(path) and not is_inside(os.path.realpath(path), os.path.realpath(loc.local)) \
                    and not is_inside(os.path.realpath(path), os.path.realpath(loc.roaming)):
                raise Blocked("This leads outside the app data folders.")
            return
        raise Blocked("Only known temporary and cache folders can be cleared.")

    if item.action == RECYCLE:
        parent = _norm(os.path.dirname(path))
        packages = _norm(os.path.join(loc.local, "Packages"))
        if parent not in {_norm(r) for r in loc.leftover_roots} | {packages}:
            raise Blocked("Only app data folders can be removed as leftovers.")
        if os.path.basename(path).lower() in PROTECTED_NAMES:
            raise Blocked("Windows or several apps share this folder.")
        return
    raise Blocked("Unknown action.")


# ------------------------------------------------------------------ Measuring

def _long(path: str) -> str:
    return path if path.startswith("\\\\") else "\\\\?\\" + os.path.normpath(path)


ONLINE_ONLY = 0x1000 | 0x400000  # cloud files that take no space on this drive


@dataclass
class Measure:
    size: int = 0
    newest: float = 0.0
    denied: bool = False
    files: int = 0


def measure(path: str, stop=lambda: False) -> Measure:
    """Size and newest change of a file or folder. Never follows links."""
    m = Measure()
    try:
        st = os.lstat(_long(path))
    except OSError:
        m.denied = True
        return m
    m.newest = max(st.st_mtime, getattr(st, "st_birthtime", 0))
    if not os.path.isdir(path) or is_link(path):
        m.size, m.files = (0 if st.st_file_attributes & ONLINE_ONLY else st.st_size), 1
        return m
    stack = [_long(path)]
    while stack and not stop():
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                        m.newest = max(m.newest, st.st_mtime, getattr(st, "st_birthtime", 0))
                        if e.is_dir(follow_symlinks=False):
                            if not e.is_junction():
                                stack.append(e.path)
                        elif not e.is_symlink():
                            m.files += 1
                            if not st.st_file_attributes & ONLINE_ONLY:
                                m.size += st.st_size
                    except OSError:
                        m.denied = True
        except OSError:
            m.denied = True
    return m


# ------------------------------------------------------------------------ Log

def data_dir() -> str:
    path = os.environ.get("JHOKJHOKE_DATA_DIR") or _data_folder(winapi.known_folder("local"))
    os.makedirs(path, exist_ok=True)
    return path


def _data_folder(local: str) -> str:
    """The app's folder. The first start after the rename takes the old folder over, with its history."""
    new, old = os.path.join(local, APP_NAME), os.path.join(local, OLD_NAME)
    if os.path.isdir(old) and not os.path.exists(new):
        try:
            os.rename(old, new)
        except OSError:
            return old  # still in use by the old version, so try again next time
    return new


def log_path() -> str:
    return os.path.join(data_dir(), "history.jsonl")


def log(action: str, target: str, status: str, freed: int = 0, message: str = "") -> None:
    entry = {"time": datetime.now().isoformat(timespec="seconds"), "action": action, "target": target,
             "status": status, "freed": freed, "message": message}
    with open(log_path(), "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def read_log() -> list[dict]:
    try:
        with open(log_path(), encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out[::-1]


def age_text(timestamp: float) -> str:
    days = int((time.time() - timestamp) / 86400)
    if timestamp < 347155200:  # before 1981 means the file has no real date
        return ""
    if days < 1:
        return "Today"
    if days < 60:
        return f"{days} day{'s' if days != 1 else ''} ago"
    return f"{days // 30} months ago" if days < 730 else f"{days // 365} years ago"
