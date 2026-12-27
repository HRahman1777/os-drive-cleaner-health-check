"""Does the cleaning the user ticked. Every path goes through core.check_allowed first."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import time
import uuid
import winreg

import psutil

from . import winapi
from .core import (ADMIN, DELETE, EMPTY_BIN, RECENT_SECONDS, RECYCLE, Blocked, Item, Locations, Result, _long,
                   check_allowed, data_dir, human, is_link, log, measure)


class InUse(Exception):
    pass


def _remove_file(path: str) -> None:
    try:
        os.unlink(path)
    except PermissionError:
        if os.path.islink(path):
            raise
        os.chmod(path, stat.S_IWRITE)  # read-only files cannot be deleted otherwise
        os.unlink(path)


def _remove_tree(path: str) -> tuple[int, int]:
    """Delete a folder without ever following links. Returns (bytes freed, things left)."""
    freed = left = 0
    if is_link(path):
        os.rmdir(path) if os.path.isdir(path) else os.unlink(path)
        return 0, 0
    with os.scandir(path) as it:
        entries = list(it)
    for e in entries:
        try:
            if e.is_junction() or (e.is_symlink() and e.is_dir()):
                os.rmdir(e.path)  # removes the link, not what it points to
            elif e.is_dir(follow_symlinks=False):
                f, n = _remove_tree(e.path)
                freed, left = freed + f, left + n
            else:
                size = e.stat(follow_symlinks=False).st_size
                _remove_file(e.path)
                freed += size
        except OSError:
            left += 1
    try:
        os.rmdir(path)
    except PermissionError:
        try:
            os.chmod(path, stat.S_IWRITE)
            os.rmdir(path)
        except OSError:
            left += 1
    except OSError:
        left += 1
    return freed, left


PROGRAM_FILES = (".exe", ".dll", ".pyd", ".node", ".ocx", ".sys", ".drv", ".com", ".scr", ".cpl", ".ax", ".so")


def _program_running_in(folder: str) -> bool:
    """True if a program or library in the folder is loaded. Windows lets such folders be renamed."""
    stack = [folder]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    if e.is_dir(follow_symlinks=False):
                        if not e.is_junction():
                            stack.append(e.path)
                    elif e.name.lower().endswith(PROGRAM_FILES) and not e.is_symlink() and winapi.is_loaded(e.path):
                        return True
        except OSError:
            continue
    return False


def _set_aside(path: str) -> str:
    """Rename a folder. Windows refuses while any file in it is open, so this shows it is free."""
    if _program_running_in(path):
        raise InUse("A program inside it is running.")
    aside = os.path.join(os.path.dirname(path), f"~jhokjhoke-{uuid.uuid4().hex[:8]}")
    try:
        os.rename(path, aside)
    except OSError as e:
        raise InUse("An app is using it, or it needs administrator rights.") from e
    return aside


def delete_path(path: str) -> tuple[int, int]:
    path = _long(path)
    if not os.path.isdir(path):
        size = os.lstat(path).st_size
        try:
            _remove_file(path)
        except OSError as e:
            raise InUse("An app is using it, or it needs administrator rights.") from e
        return size, 0
    aside = _set_aside(path)
    freed, left = _remove_tree(aside)
    if left and os.path.isdir(aside) and not os.path.exists(path):
        os.rename(aside, path)  # keep the original name for whatever could not go
    return freed, left


def recycle_path(path: str, drive: str) -> int:
    size = measure(path).size
    capacity, switched_off = winapi.recycle_bin_limits(drive)
    used, count = winapi.recycle_bin_info(drive)
    # Windows deletes for good when something does not fit, so stop before that.
    if switched_off:
        raise Blocked("Your Recycle Bin is switched off for this drive, so this could not be undone.")
    if capacity is None:
        raise Blocked("The size limit of your Recycle Bin could not be read, so this might not be undoable.")
    if size > capacity:
        raise Blocked(f"It is larger than your Recycle Bin allows ({human(capacity)}), so Windows would delete it for good. "
                      "Raise the limit in Recycle Bin properties, or remove it yourself in Explorer.")
    if used + size > capacity:
        raise Blocked(f"Your Recycle Bin is too full to hold it ({human(used)} of {human(capacity)} used). Empty the bin first.")
    os.rename(_set_aside(_long(path)), path)  # only checks that nothing in it is open
    winapi.move_to_recycle_bin(path)
    if os.path.lexists(path):
        raise OSError("Windows left some of it in place.")
    if winapi.recycle_bin_info(drive)[1] <= count:
        raise OSError("It is gone from its folder, but it did not show up in the Recycle Bin.")
    return size


def _running(names: tuple[str, ...]) -> str:
    wanted = {n.lower() for n in names}
    for p in psutil.process_iter(["name"]) if wanted else ():
        if (p.info["name"] or "").lower() in wanted:
            return p.info["name"]
    return ""


def clean_one(item: Item, loc: Locations) -> Result:
    try:
        check_allowed(item, loc)
        if item.action == EMPTY_BIN:
            size, _ = winapi.recycle_bin_info(loc.drive)
            winapi.empty_recycle_bin(loc.drive)
            return Result(item, "done", size)
        running = _running(item.close_first)
        if running:
            return Result(item, "skipped", 0, f"Close {running} first, then try again.")
        if not os.path.lexists(item.path):
            return Result(item, "skipped", 0, "It is already gone.")
        if item.action == RECYCLE:
            recycle_path(item.path, loc.drive)
            return Result(item, "done", 0, "Moved to the Recycle Bin. The space comes back when you empty the bin.")
        freed, left = delete_path(item.path)
        return Result(item, "partly", freed, f"{left} files or folders were in use and stayed.") if left else Result(item, "done", freed)
    except (Blocked, InUse) as e:
        return Result(item, "skipped", 0, str(e))
    except OSError as e:
        return Result(item, "failed", 0, str(e))


def clean(items: list[Item], loc: Locations, progress=lambda text: None, stop=lambda: False) -> list[Result]:
    results = []
    # The bin is emptied first, so it never swallows what this run moves into it.
    for item in sorted((i for i in items if i.action != ADMIN), key=lambda i: i.action != EMPTY_BIN):
        if stop():
            break
        progress(item.name)
        results.append(clean_one(item, loc))
    admin_items = [i for i in items if i.action == ADMIN]
    if admin_items and not stop():
        progress("Waiting for the Windows cleanup, which can take several minutes")
        results += _clean_admin(admin_items, loc)
    for r in results:
        log({RECYCLE: "Move to Recycle Bin", EMPTY_BIN: "Empty Recycle Bin"}.get(r.item.action, "Delete"),
            r.item.path or r.item.name, r.status, r.freed, r.message)
    return results


# ------------------------------------------------------ Work that needs admin
# The admin helper only accepts these fixed task names, never a path.

def _clean_admin(items: list[Item], loc: Locations) -> list[Result]:
    try:
        answers = run_admin_tasks([i.task for i in items])
    except winapi.ElevationDeclined as e:
        return [Result(i, "skipped", 0, str(e)) for i in items]
    except (OSError, ValueError) as e:
        return [Result(i, "failed", 0, str(e)) for i in items]
    return [Result(i, *answers.get(i.task, ("failed", 0, "No answer from the administrator step."))) for i in items]


def app_command() -> tuple[str, list[str], str]:
    if getattr(sys, "frozen", False):
        return sys.executable, [], os.path.dirname(sys.executable)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return pythonw, ["-m", "cleaner"], root


def run_admin_tasks(tasks: list[str]) -> dict[str, tuple[str, int, str]]:
    if winapi.is_admin():
        return perform_admin_tasks(tasks)
    answer = os.path.join(data_dir(), f"admin-{uuid.uuid4().hex}.json")
    exe, args, cwd = app_command()
    try:
        winapi.run_as_admin(exe, args + ["--admin-tasks", answer, *tasks], cwd)
        with open(answer, encoding="utf-8") as f:
            return {k: tuple(v) for k, v in json.load(f).items()}
    except FileNotFoundError as e:
        raise OSError("The administrator step ended without an answer.") from e
    finally:
        if os.path.exists(answer):
            os.unlink(answer)


def admin_main(argv: list[str]) -> int:
    answer, tasks = argv[0], argv[1:]
    results = perform_admin_tasks(tasks)
    with open(answer, "x", encoding="utf-8") as f:
        json.dump(results, f)
    return 0


def perform_admin_tasks(tasks: list[str], loc: Locations | None = None) -> dict[str, tuple[str, int, str]]:
    loc = loc or Locations.real()
    out = {}
    for task in tasks:
        try:
            if task.startswith("startup|"):
                from . import startup
                _, source, state, name = task.split("|", 3)
                startup.apply_machine_change(source, name, state == "on")
                out[task] = ("done", 0, "")
            elif task in ADMIN_TASKS:
                out[task] = ADMIN_TASKS[task](loc)
            else:
                out[task] = ("failed", 0, "Unknown task.")
        except Exception as e:  # one failed task must not lose the others' answers
            out[task] = ("failed", 0, str(e))
    return out


def _run(loc: Locations, exe: str, *args: str, timeout: int = 5400) -> tuple[int, str]:
    path = os.path.join(loc.windows, "System32", *exe.split("/"))
    p = subprocess.run([path, *args], capture_output=True, text=True, errors="replace", timeout=timeout,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    return p.returncode, (p.stdout + p.stderr).strip()


def _clear_children(folder: str, keep_recent: bool = False) -> tuple[int, int]:
    freed = left = 0
    if not os.path.isdir(folder) or is_link(folder):
        return 0, 0
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        try:
            if keep_recent and time.time() - measure(path).newest < RECENT_SECONDS:
                continue
            if is_link(path):
                continue
            f, n = delete_path(path)
            freed, left = freed + f, left + n
        except (OSError, InUse):
            left += 1
    return freed, left


def _answer(freed: int, left: int) -> tuple[str, int, str]:
    return ("partly", freed, f"{left} files or folders were in use and stayed.") if left else ("done", freed, "")


def _windows_temp(loc):
    return _answer(*_clear_children(os.path.join(loc.windows, "Temp"), keep_recent=True))


def _system_wer(loc):
    base = os.path.join(loc.programdata, "Microsoft", "Windows", "WER")
    a, b = (_clear_children(os.path.join(base, n)) for n in ("ReportArchive", "ReportQueue"))
    return _answer(a[0] + b[0], a[1] + b[1])


def _memory_dumps(loc):
    freed = left = 0
    for name in ("Minidump", "LiveKernelReports"):
        f, n = _clear_children(os.path.join(loc.windows, name))
        freed, left = freed + f, left + n
    dump = os.path.join(loc.windows, "MEMORY.DMP")
    if os.path.isfile(dump) and not is_link(dump):
        try:
            freed += delete_path(dump)[0]
        except InUse:
            left += 1
    return _answer(freed, left)


def _restart_pending() -> bool:
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                        r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired"))
        return True
    except OSError:
        return False


def _wu_download(loc):
    if _restart_pending():
        return "skipped", 0, "An update is waiting for a restart. Restart Windows first, then try again."
    stopped = []
    try:
        for name in ("wuauserv", "bits"):
            if psutil.win_service_get(name).status() == "running":
                stopped.append(name)
                _run(loc, "net.exe", "stop", name, "/y", timeout=180)
                if psutil.win_service_get(name).status() != "stopped":
                    return "skipped", 0, "Windows Update is busy. Try again later."
        return _answer(*_clear_children(os.path.join(loc.windows, "SoftwareDistribution", "Download")))
    finally:
        for name in stopped:
            _run(loc, "net.exe", "start", name, timeout=180)


def _free(loc) -> int:
    return psutil.disk_usage(loc.drive).free


def _component_store(loc):
    before = _free(loc)
    code, text = _run(loc, "Dism.exe", "/Online", "/English", "/Cleanup-Image", "/StartComponentCleanup")
    if code not in (0, 3010):
        return "failed", 0, f"DISM stopped with code {code}. {text[-200:]}"
    return "done", max(0, _free(loc) - before), "Size is the change in free space." + (" Restart to finish." if code == 3010 else "")


def _delivery_optimization(loc):
    before = _free(loc)
    code, text = _run(loc, "WindowsPowerShell/v1.0/powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                      "$ErrorActionPreference='Stop'; Delete-DeliveryOptimizationCache -Force", timeout=600)
    return ("done", max(0, _free(loc) - before), "Size is the change in free space.") if code == 0 else ("failed", 0, text[-200:])


CLEANMGR_SLOT = "StateFlags0417"
VOLUME_CACHES = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches"


def _cleanmgr(loc, handlers: list[str], folders: list[str]) -> tuple[str, int, str]:
    """Run Windows' own Disk Cleanup for only the named handlers."""
    before, flagged = _free(loc), []
    access = winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY
    try:
        for handler in handlers:
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, VOLUME_CACHES + "\\" + handler, 0, access) as k:
                    winreg.SetValueEx(k, CLEANMGR_SLOT, 0, winreg.REG_DWORD, 2)
                flagged.append(handler)
            except FileNotFoundError:
                pass
        if not flagged:
            return "failed", 0, "Disk Cleanup on this PC does not offer this option."
        _run(loc, "cleanmgr.exe", "/sagerun:417")
    finally:
        for handler in flagged:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, VOLUME_CACHES + "\\" + handler, 0, access) as k:
                winreg.DeleteValue(k, CLEANMGR_SLOT)
    freed = max(0, _free(loc) - before)
    if any(os.path.exists(os.path.join(loc.drive, f)) for f in folders):
        return "partly", freed, "Disk Cleanup finished, but some of it is still there. Try Settings > System > Storage > Temporary files."
    return "done", freed, "Size is the change in free space."


ADMIN_TASKS = {
    "windows_temp": _windows_temp,
    "system_wer": _system_wer,
    "memory_dumps": _memory_dumps,
    "wu_download": _wu_download,
    "component_store": _component_store,
    "delivery_optimization": _delivery_optimization,
    "windows_old": lambda loc: _cleanmgr(loc, ["Previous Installations"], ["Windows.old"]),
    "setup_files": lambda loc: _cleanmgr(loc, ["Temporary Setup Files", "Windows ESD installation files", "Windows Upgrade Log Files"],
                                         ["$Windows.~BT", "$Windows.~WS"]),
}
