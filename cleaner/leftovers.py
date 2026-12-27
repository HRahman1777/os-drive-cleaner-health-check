"""Guesses which AppData and ProgramData folders belong to apps that are gone. Only reads."""
from __future__ import annotations

import os
import re
import shutil
import time
import winreg

import psutil

from .core import GUESS, PROTECTED_NAMES, RECYCLE, Item, Locations, is_link, measure

ROAMING, LOCAL, SHARED, STORE = "App settings (Roaming)", "App data (Local)", "Shared app data (ProgramData)", "Microsoft Store apps"
GROUPS = [LOCAL, ROAMING, SHARED, STORE]

UNINSTALL = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
PACKAGES = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
# Words too common to prove that a folder belongs to an installed app
WEAK = set("""the for and app apps application software inc ltd llc corp corporation company technologies technology team tools
tool studio setup update updater service services client server desktop windows microsoft user files file data bit x64 x86 edition
version free pro professional community system systems media manager driver drivers package installer international group co gmbh
project open source foundation development contributors solutions nodejs cache kit web launcher runtime plugin""".split())
# Folder name -> command or app that owns it
OWNERS = {"npm": "npm", "npm-cache": "npm", "node-gyp": "npm", "nuget": "dotnet", "go-build": "go", "gopls": "go", "goimports": "go",
          "go": "go", "pip": "pip", "yarn": "yarn", "composer": "composer", "composersetup": "composer", "code": "code",
          "jupyter": "jupyter", "docker": "docker", "subversion": "svn", "pnpm": "pnpm", "pnpm-cache": "pnpm",
          "pnpm-state": "pnpm", "chocolatey": "choco", "sun": "java", "hd-player": "bluestacks"}


def words(text: str) -> set[str]:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    return {w for w in re.findall(r"[^\W_]+", text.lower()) if len(w) >= 3 and not w.isdigit() and w not in WEAK}


def squash(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.lower())


def _subkeys(root, path, access=0):
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_READ | access) as key:
            for i in range(winreg.QueryInfoKey(key)[0]):
                yield winreg.EnumKey(key, i)
    except OSError:
        return


def installed_names(loc: Locations) -> set[str]:
    """Every name that hints at something installed: registry, folders, running programs."""
    names: set[str] = set()
    for root, view in ((winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY), (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
                       (winreg.HKEY_CURRENT_USER, 0)):
        for sub in _subkeys(root, UNINSTALL, view):
            try:
                with winreg.OpenKey(root, UNINSTALL + "\\" + sub, 0, winreg.KEY_READ | view) as key:
                    for value in ("DisplayName", "Publisher", "InstallLocation"):
                        try:
                            text = str(winreg.QueryValueEx(key, value)[0])
                        except OSError:
                            continue
                        names.add(os.path.basename(text.strip('" \\')) if value == "InstallLocation" else text)
            except OSError:
                pass
            if not sub.startswith("{"):
                names.add(sub)
    folders = [os.environ.get(v, "") for v in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432")]
    for folder in set(folders) | {os.path.join(loc.local, "Programs"), loc.drive}:
        try:
            names.update(e.name for e in os.scandir(folder) if e.is_dir())
        except OSError:
            pass
    for proc in psutil.process_iter(["name", "exe"]):
        names.add(os.path.splitext(proc.info["name"] or "")[0])
        names.update((proc.info["exe"] or "").split("\\")[1:-1])
    names.update(package.split("_")[0] for package in installed_packages())
    return {n for n in names if n}


def installed_packages() -> set[str]:
    return set(_subkeys(winreg.HKEY_CURRENT_USER, PACKAGES))


class Matcher:
    def __init__(self, names: set[str]):
        self.squashed = {squash(n) for n in names} - {""}
        self.words = set().union(*(words(n) for n in names)) if names else set()

    def owner_found(self, folder: str) -> bool:
        flat = squash(folder)
        if flat in self.squashed or words(folder) & self.words:
            return True
        if len(flat) >= 4 and any(flat in n for n in self.squashed):
            return True
        if any(len(n) >= 5 and n not in WEAK and n in flat for n in self.squashed):
            return True
        command = OWNERS.get(folder.lower())
        return bool(shutil.which(command or folder)) or (command is not None and command in self.words)


def scan(loc: Locations, progress=lambda text: None, stop=lambda: False, names: set[str] | None = None,
         packages: set[str] | None = None) -> list[Item]:
    progress("Reading installed apps")
    matcher = Matcher(installed_names(loc) if names is None else names)
    items: list[Item] = []

    def add(group, path, name, why):
        progress(name)
        m = measure(path, stop)
        used = " Something in it changed in the last 30 days, so an app may still use it." if time.time() - m.newest < 30 * 86400 else ""
        items.append(Item(group, name, RECYCLE, path, m.size, m.denied, GUESS, why + used, modified=m.newest))

    for group, root in ((LOCAL, loc.local), (LOCAL, loc.locallow), (ROAMING, loc.roaming), (SHARED, loc.programdata)):
        try:
            entries = sorted(os.scandir(root), key=lambda e: e.name.lower())
        except OSError:
            continue
        for e in entries:
            if stop():
                return items
            if not e.is_dir(follow_symlinks=False) or is_link(e.path) or e.name.lower() in PROTECTED_NAMES:
                continue
            if not matcher.owner_found(e.name):
                add(group, e.path, e.name, "No installed or running app matches this name.")

    packages = installed_packages() if packages is None else packages
    families = {(p.split("_")[0] + "_" + p.split("_")[-1]).lower() for p in packages}
    if families:  # an empty list means it could not be read, so guess nothing
        try:
            entries = list(os.scandir(os.path.join(loc.local, "Packages")))
        except OSError:
            entries = []
        for e in entries:
            if stop():
                break
            system = e.name.lower().startswith(("microsoft.", "microsoftwindows.", "windows.", "windows_", "oice_")) or "_cw5n1h2txyewy" in e.name.lower()
            if e.is_dir(follow_symlinks=False) and not is_link(e.path) and "_" in e.name and not system \
                    and e.name.lower() not in families:
                add(STORE, e.path, e.name, "This Store app is not installed for you.")
    return items
