"""Finds temporary files, caches, crash dumps and Windows Update leftovers. Only reads."""
from __future__ import annotations

import glob
import os
import time

from . import winapi
from .core import (ADMIN, CHECK, DELETE, EMPTY_BIN, RECENT_SECONDS, SAFE, Item, Locations, is_link, measure)

TEMP, BROWSER, APPCACHE, CRASH, BIN, UPDATE = (
    "Temporary files", "Browser caches", "App and developer caches", "Crash reports", "Recycle Bin", "Windows Update and system")
GROUPS = [TEMP, BROWSER, APPCACHE, CRASH, BIN, UPDATE]

CHROMIUM = [
    ("Chrome", "local", r"Google\Chrome\User Data", "chrome.exe"),
    ("Edge", "local", r"Microsoft\Edge\User Data", "msedge.exe"),
    ("Brave", "local", r"BraveSoftware\Brave-Browser\User Data", "brave.exe"),
    ("Vivaldi", "local", r"Vivaldi\User Data", "vivaldi.exe"),
    ("Opera", "local", r"Opera Software\Opera Stable", "opera.exe"),
]
FIREFOX = [("Firefox", r"Mozilla\Firefox\Profiles", "firefox.exe"),
           ("Basilisk", r"Moonchild Productions\Basilisk\Profiles", "basilisk.exe")]
# Only pure caches. Never cookies, passwords, history, site data or sessions.
CHROMIUM_CACHES = ["Cache", "Code Cache", "GPUCache", "DawnCache", "DawnGraphiteCache", "DawnWebGPUCache"]
CHROMIUM_SHARED = ["ShaderCache", "GrShaderCache", "GraphiteDawnCache"]

APP_CACHES = [
    ("pip downloads", "local", r"pip\Cache", ()),
    ("npm downloads", "local", r"npm-cache\_cacache", ("node.exe",)),
    ("npx packages", "local", r"npm-cache\_npx", ("node.exe",)),
    ("Yarn downloads", "local", r"Yarn\Cache", ("node.exe",)),
    ("pnpm metadata", "local", "pnpm-cache", ("node.exe",)),
    ("NuGet downloads", "local", r"NuGet\v3-cache", ()),
    ("Go build cache", "local", "go-build", ("go.exe", "gopls.exe")),
    ("Composer downloads", "local", r"Composer\files", ()),
    ("node-gyp headers", "local", r"node-gyp\Cache", ()),
    ("electron-builder downloads", "local", r"electron-builder\Cache", ()),
    ("Electron downloads", "local", r"electron\Cache", ()),
    *[(f"VS Code: {n}", "roaming", rf"Code\{n}", ("Code.exe",)) for n in ("Cache", "CachedData", "CachedExtensionVSIXs", "Code Cache", "GPUCache")],
    *[(f"{app}: {n}", "roaming", rf"{folder}\{n}", (exe,)) for app, folder, exe in
      (("Slack", "Slack", "slack.exe"), ("Discord", "discord", "Discord.exe"), ("Postman", "Postman", "Postman.exe"))
      for n in ("Cache", "Code Cache", "GPUCache")],
]


def cache_folders(loc: Locations) -> list[tuple[str, str, str, tuple[str, ...]]]:
    """(path, group, name, programs to close first) for every cache folder that exists."""
    out = []

    def add(path, group, name, close=()):
        if os.path.isdir(path) and not is_link(path):
            out.append((path, group, name, tuple(close)))

    for name, base, rel, exe in CHROMIUM:
        root = os.path.join(getattr(loc, base), rel)
        for profile in [root] + sorted(glob.glob(os.path.join(glob.escape(root), "Default"))
                                       + glob.glob(os.path.join(glob.escape(root), "Profile *"))
                                       + glob.glob(os.path.join(glob.escape(root), "Guest Profile"))):
            label = name if profile == root else f"{name} ({os.path.basename(profile)})"
            for cache in CHROMIUM_CACHES + (CHROMIUM_SHARED if profile == root else []):
                add(os.path.join(profile, cache), BROWSER, f"{label}: {cache}", (exe,))
    for name, rel, exe in FIREFOX:
        for profile in sorted(glob.glob(os.path.join(glob.escape(os.path.join(loc.local, rel)), "*"))):
            for cache in ("cache2", "startupCache", "shader-cache"):
                add(os.path.join(profile, cache), BROWSER, f"{name}: {cache}", (exe,))
    for name, base, rel, close in APP_CACHES:
        add(os.path.join(getattr(loc, base), rel), APPCACHE, name, close)
    for sub in ("ReportArchive", "ReportQueue"):
        add(os.path.join(loc.local, "Microsoft", "Windows", "WER", sub), CRASH, f"Error reports ({sub})")
    return out


def _entries(folder: str) -> list[os.DirEntry]:
    try:
        with os.scandir(folder) as it:
            return [e for e in it if not e.is_symlink() and not e.is_junction()]
    except OSError:
        return []


def _looks_like_work(folder: str) -> bool:
    """A repository or database kept in Temp, at the top or one level down."""
    level = _entries(folder)
    for sub in [e for e in level if e.is_dir()][:50]:
        level += _entries(sub.path)
    return any(e.name.lower() in (".git", ".svn", "ibdata1", "pg_version") for e in level)


def _files_measure(paths: list[str]):
    size, denied, found = 0, False, False
    for path in paths:
        if os.path.lexists(path):
            m = measure(path)
            found, size, denied = True, size + m.size, denied or m.denied
    return found, size, denied


def scan(loc: Locations, progress=lambda text: None, stop=lambda: False) -> list[Item]:
    items: list[Item] = []
    now = time.time()

    progress("Temporary files")
    for e in _entries(loc.temp):
        if stop():
            return items
        own = os.path.normcase(e.path) == os.path.normcase(loc.app_temp or "-")
        if own:
            continue
        m = measure(e.path, stop)
        recent = now - m.newest < RECENT_SECONDS
        note = "Left by an app and not changed for more than a day."
        if recent:
            note = "Changed in the last 24 hours, so a running app may still need it."
        elif _looks_like_work(e.path):
            note = "It holds a code repository or a database, so make sure you don't need it."
        items.append(Item(TEMP, e.name, DELETE, e.path, m.size, m.denied, SAFE if note.startswith("Left") else CHECK,
                          note, modified=m.newest))

    for path, group, name, close in cache_folders(loc):
        if stop():
            return items
        progress(name)
        m = measure(path, stop)
        if m.size or m.denied:
            items.append(Item(group, name, DELETE, path, m.size, m.denied, SAFE,
                              "The app builds this again when it needs it, so it may start or load slower once."
                              if group != CRASH else "Reports about past crashes. Only useful for troubleshooting.",
                              close_first=close, modified=m.newest))

    progress("Crash dumps")
    for e in _entries(os.path.join(loc.local, "CrashDumps")):
        m = measure(e.path)
        items.append(Item(CRASH, e.name, DELETE, e.path, m.size, m.denied, SAFE,
                          "Memory saved when an app crashed. Only useful for troubleshooting.", modified=m.newest))

    progress("Recycle Bin")
    size, count = winapi.recycle_bin_info(loc.drive)
    if count:
        items.append(Item(BIN, f"Recycle Bin on {loc.drive[:2]} ({count:,} items)", EMPTY_BIN, "", size, False, CHECK,
                          "Empties your Recycle Bin on this drive. Look inside first if you might want something back."))

    progress("Windows Update")
    win = loc.windows

    def admin(name, task, paths, note, advice=SAFE, always=False, group=UPDATE):
        found, size, denied = _files_measure(paths)
        if always or (found and (size or denied)):
            items.append(Item(group, name, ADMIN, paths[0] if paths else "", size if found and (size or not denied) else None,
                              denied and size > 0, advice, note, task=task))

    admin("Downloaded update files", "wu_download", [os.path.join(win, "SoftwareDistribution", "Download")],
          "Updates that Windows already downloaded. Windows downloads again anything it still needs.")
    admin("Old Windows component versions", "component_store", [],
          "Replaced versions of Windows files, cleaned by the Windows tool DISM. It can take 10 minutes or more. "
          "You may not be able to uninstall older updates afterwards. Windows only reports the size to administrators.", always=True)
    admin("Previous Windows version (Windows.old)", "windows_old", [os.path.join(loc.drive, "Windows.old")],
          "The Windows you upgraded from. After clearing it, you can't go back to that version, and any files left inside are gone.", CHECK)
    admin("Windows setup files", "setup_files", [os.path.join(loc.drive, n) for n in ("$Windows.~BT", "$Windows.~WS", "ESD")],
          "Left over from a Windows upgrade. Keep them if an upgrade is waiting to install.", CHECK)
    admin("Update files shared with other PCs", "delivery_optimization",
          [os.path.join(win, "ServiceProfiles", "NetworkService", "AppData", "Local", "Microsoft", "Windows", "DeliveryOptimization", "Cache")],
          "The Delivery Optimization cache. Windows fills it again when needed.")
    admin("Windows temporary files", "windows_temp", [os.path.join(win, "Temp")],
          "Files in the Windows Temp folder. Anything changed in the last 24 hours is kept.", group=TEMP)
    admin("Windows crash dumps", "memory_dumps", [os.path.join(win, n) for n in ("MEMORY.DMP", "Minidump", "LiveKernelReports")],
          "Saved after blue screens. Keep them if you are investigating a crash.", CHECK, group=CRASH)
    admin("Windows error reports", "system_wer",
          [os.path.join(loc.programdata, "Microsoft", "Windows", "WER", n) for n in ("ReportArchive", "ReportQueue")],
          "Reports about past crashes. Only useful for troubleshooting.", group=CRASH)
    return items
