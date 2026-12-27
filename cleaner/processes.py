"""Memory use per app, and closing apps."""
from __future__ import annotations

import functools
import os
import time
from dataclasses import dataclass, field

import psutil

from . import winapi


@dataclass
class AppUse:
    name: str
    exe: str
    title: str
    memory: int = 0
    procs: list[psutil.Process] = field(default_factory=list)
    protected: str = ""            # why the app may not close it


@functools.lru_cache(maxsize=2048)
def _title(exe: str) -> str:
    return winapi.file_description(exe) if exe else ""


def list_apps() -> list[AppUse]:
    memory = winapi.private_memory_by_pid()
    windows = os.path.normcase(winapi.known_folder("windows")) + "\\"
    me = psutil.Process()
    own = {me.pid} | {p.pid for p in me.parents() if p.name().lower() == me.name().lower()}
    user = me.username()
    apps: dict[tuple[str, str], AppUse] = {}
    for p in psutil.process_iter(["name", "exe", "username"]):
        if p.pid == 0:
            continue
        name, exe = p.info["name"] or f"Process {p.pid}", p.info["exe"] or ""
        if p.pid in own:
            why = "This app"
        elif not exe or p.info["username"] != user:
            why = "Runs as Windows or another account"
        elif os.path.normcase(exe).startswith(windows):
            why = "Part of Windows"
        else:
            why = ""
        app = apps.setdefault((name.lower(), why), AppUse(name, exe, _title(exe) or name, protected=why))
        app.memory += memory.get(p.pid, 0)
        app.procs.append(p)
    return sorted(apps.values(), key=lambda a: -a.memory)


def close_politely(app: AppUse, wait: float = 5) -> list[psutil.Process]:
    """Ask the app's windows to close, as clicking X does. Returns what is still running."""
    if app.protected:
        raise PermissionError(app.protected)
    alive = [p for p in app.procs if p.is_running()]
    windows = winapi.windows_of({p.pid for p in alive})
    for hwnd in windows:
        winapi.ask_window_to_close(hwnd)
    if not windows:
        return alive
    return psutil.wait_procs(alive, timeout=wait)[1]


def force_close(app: AppUse, wait: float = 5) -> list[psutil.Process]:
    if app.protected:
        raise PermissionError(app.protected)
    for p in app.procs:
        try:
            p.terminate()  # psutil checks that the process id was not reused
        except psutil.Error:
            pass
    time.sleep(0.1)
    return psutil.wait_procs([p for p in app.procs if p.is_running()], timeout=wait)[1]
