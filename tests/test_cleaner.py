import glob
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.error
import winreg
from datetime import datetime

import psutil
import pytest

from cleaner import cleaning, core, health, junk, largefiles, leftovers, processes, startup, winapi
from cleaner.core import ADMIN, CHECK, DELETE, RECYCLE, SAFE, Blocked, Item, check_allowed
from conftest import make


def P(p):
    return pathlib.Path(p)


def item(path, action=DELETE, **kw):
    return Item("g", os.path.basename(str(path)), action, str(path), **kw)


def junction(link, target):
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


# ------------------------------------------------------------------ scanning

def test_scan_finds_junk_and_changes_nothing(loc, tmp_path):
    make(P(loc.temp) / "fresh" / "a.txt", 10)                 # created now, so it counts as recent
    make(P(loc.temp) / "repo" / ".git" / "HEAD")
    make(P(loc.local) / "Google/Chrome/User Data/Default/Cache/f", 500)
    make(P(loc.local) / "Google/Chrome/User Data/Default/Login Data", 500)
    make(P(loc.local) / "CrashDumps/app.dmp", 70)
    make(P(loc.windows) / "SoftwareDistribution/Download/u.cab", 900)
    before = sorted(str(p) for p in tmp_path.rglob("*"))
    found = {i.name: i for i in junk.scan(loc)}
    assert sorted(str(p) for p in tmp_path.rglob("*")) == before
    assert found["fresh"].advice == CHECK and not found["fresh"].recommended
    assert found["Chrome (Default): Cache"].size == 500 and found["Chrome (Default): Cache"].advice == SAFE
    assert found["app.dmp"].size == 70
    assert found["Downloaded update files"].size == 900 and found["Downloaded update files"].action == ADMIN
    assert not any("Login" in (i.path or "") for i in found.values())


def test_old_temp_is_safe_but_repositories_are_not(loc, monkeypatch):
    make(P(loc.temp) / "old" / "a.txt")
    make(P(loc.temp) / "work" / "proj" / ".git" / "HEAD")
    monkeypatch.setattr(junk, "RECENT_SECONDS", -10)
    found = {i.name: i for i in junk.scan(loc)}
    assert found["old"].advice == SAFE
    assert found["work"].advice == CHECK


def test_running_app_folder_is_never_listed(loc):
    make(P(loc.temp) / "_MEI1" / "a.dll")
    loc.app_temp = os.path.join(loc.temp, "_MEI1")
    assert "_MEI1" not in {i.name for i in junk.scan(loc)}
    with pytest.raises(Blocked):
        check_allowed(item(loc.app_temp), loc)


def test_leftovers_match_installed_names(loc):
    for name in ("Contoso Player", "GoneApp", "Microsoft", "FabrikamSync"):
        make(P(loc.roaming) / name / "s.json")
    (P(loc.local) / "Packages" / "Old.App_abc123").mkdir(parents=True)
    (P(loc.local) / "Packages" / "Kept.App_abc123").mkdir(parents=True)
    found = leftovers.scan(loc, names={"Contoso Player 4.2", "Fabrikam Sync"}, packages={"Kept.App_1.0_x64__abc123"})
    assert {i.name for i in found} == {"GoneApp", "Old.App_abc123"}
    assert all(i.advice == "Guess" and i.action == RECYCLE for i in found)


def test_no_store_guesses_when_package_list_is_unreadable(loc):
    (P(loc.local) / "Packages" / "Some.App_abc").mkdir(parents=True)
    assert leftovers.scan(loc, names={"x"}, packages=set()) == []


def test_large_files(tmp_path):
    make(tmp_path / "a" / "b" / "big.bin", 3 << 20)
    make(tmp_path / "a" / "small.bin", 1 << 20)
    report = largefiles.scan(str(tmp_path))
    assert report.files[0][:2] == (3 << 20, str(tmp_path / "a" / "b" / "big.bin"))
    assert (4 << 20, str(tmp_path / "a")) in report.folders
    assert report.file_count == 2


# -------------------------------------------------------------- safety rules

@pytest.mark.parametrize("bad", [
    lambda l: l.temp, lambda l: l.local, lambda l: l.windows, lambda l: "C:\\", lambda l: "",
    lambda l: os.path.join(l.local, "Google"), lambda l: os.path.join(l.temp, "x", "..", "..", "Google"),
    lambda l: os.path.join(l.temp, "a", "nested"), lambda l: os.path.expanduser("~\\Documents\\x.txt"),
    lambda l: os.path.join(l.windows, "System32"), lambda l: "relative\\path",
])
def test_delete_is_blocked_outside_known_junk(loc, bad):
    with pytest.raises(Blocked):
        check_allowed(item(bad(loc)), loc)


@pytest.mark.parametrize("bad", ["Microsoft", "Packages", "TEMP", "programs", "Foo\\Bar"])
def test_recycle_is_blocked_for_shared_folders(loc, bad):
    with pytest.raises(Blocked):
        check_allowed(item(os.path.join(loc.local, bad), RECYCLE), loc)


def test_link_in_temp_is_blocked(loc, tmp_path):
    keep = make(tmp_path / "personal" / "photo.jpg")
    link = P(loc.temp) / "link"
    junction(link, keep.parent)
    assert "link" not in {i.name for i in junk.scan(loc)}
    assert cleaning.clean_one(item(link), loc).status == "skipped"
    assert keep.exists()


# ------------------------------------------------------------------ cleaning

def test_delete_does_not_follow_links_and_handles_read_only(loc, tmp_path):
    keep = make(tmp_path / "personal" / "photo.jpg")
    junk_dir = P(loc.temp) / "old"
    ro = make(junk_dir / "sub" / "ro.txt", 40)
    os.chmod(ro, 0o444)
    junction(junk_dir / "sub" / "link", keep.parent)
    result = cleaning.clean_one(item(junk_dir), loc)
    assert (result.status, result.freed) == ("done", 40), result.message
    assert not junk_dir.exists() and keep.exists()


def test_long_paths(loc):
    deep = "\\\\?\\" + os.path.join(loc.temp, "deep", *["d" * 60] * 6)
    os.makedirs(deep)
    with open(deep + "\\f.txt", "wb") as f:
        f.write(b"1234")
    result = cleaning.clean_one(item(os.path.join(loc.temp, "deep")), loc)
    assert (result.status, result.freed) == ("done", 4)


def test_folder_in_use_stays_whole(loc):
    a = make(P(loc.temp) / "busy" / "a.txt")
    b = make(P(loc.temp) / "busy" / "z" / "b.txt")
    with open(b):
        result = cleaning.clean_one(item(a.parent), loc)
    assert result.status == "skipped" and a.exists() and b.exists()


def test_folder_with_loaded_program_stays_whole(loc):
    exe = P(loc.temp) / "prog" / "ping2.exe"
    exe.parent.mkdir()
    exe.write_bytes((P(os.environ["SystemRoot"]) / "System32" / "PING.EXE").read_bytes())
    other = make(exe.parent / "data.txt")
    p = subprocess.Popen([str(exe), "-n", "60", "127.0.0.1"], stdout=subprocess.DEVNULL)
    try:
        time.sleep(0.5)
        assert cleaning.clean_one(item(exe.parent), loc).status == "skipped"
        assert other.exists()
    finally:
        p.kill()
        p.wait()


def test_cache_is_skipped_while_its_app_runs(loc):
    cache = make(P(loc.local) / "Google/Chrome/User Data/Default/Cache/f").parent
    me = psutil.Process().name()
    result = cleaning.clean_one(item(cache, close_first=(me,)), loc)
    assert result.status == "skipped" and "Close" in result.message and cache.exists()
    assert cleaning.clean_one(item(cache), loc).status == "done"


def _bin_entries(original):
    """The bin's own record files for one original path."""
    out = []
    for info in glob.glob("C:\\$Recycle.Bin\\*\\$I*"):
        try:
            if original.lower() in P(info).read_bytes().decode("utf-16-le", "ignore").lower():
                out.append(info)
        except OSError:
            pass
    return out


@pytest.mark.desktop
def test_leftover_goes_to_recycle_bin(loc):
    folder = make(P(loc.roaming) / "JhokjhokeDummyLeftover" / "s.json", 55).parent
    result = cleaning.clean([item(folder, RECYCLE)], loc)[0]
    records = _bin_entries(str(folder))
    try:
        assert result.status == "done", result.message
        assert not folder.exists() and len(records) == 1
        held = P(records[0].replace("$I", "$R", 1) if "$Recycle" not in records[0]
                 else os.path.join(os.path.dirname(records[0]), os.path.basename(records[0]).replace("$I", "$R", 1)))
        assert (held / "s.json").read_bytes() == b"x" * 55
        assert core.read_log()[0]["action"] == "Move to Recycle Bin"
    finally:  # take only this dummy back out of the bin
        for info in records:
            held = os.path.join(os.path.dirname(info), os.path.basename(info).replace("$I", "$R", 1))
            cleaning._remove_tree(held)
            os.unlink(info)


@pytest.mark.parametrize("limits,used", [((10, False), 0), ((None, False), 0), ((10**9, True), 0), ((100, False), 80)])
def test_never_deletes_for_good_when_bin_cannot_hold_it(loc, monkeypatch, limits, used):
    folder = make(P(loc.roaming) / "Gone" / "s.json", 55).parent
    monkeypatch.setattr(winapi, "recycle_bin_limits", lambda d: limits)
    monkeypatch.setattr(winapi, "recycle_bin_info", lambda d: (used, 1))
    assert cleaning.clean_one(item(folder, RECYCLE), loc).status == "skipped"
    assert folder.exists()


# -------------------------------------------------------------- admin helper

def test_admin_tasks_on_dummy_windows(loc, monkeypatch):
    new = make(P(loc.windows) / "Temp" / "new.txt", 5, age_days=0)
    make(P(loc.windows) / "Minidump" / "m.dmp", 30)
    make(P(loc.windows) / "MEMORY.DMP", 20)
    system = make(P(loc.windows) / "System32" / "keep.dll")
    make(P(loc.programdata) / "Microsoft/Windows/WER/ReportArchive/r/x.wer", 7)
    out = cleaning.perform_admin_tasks(["windows_temp", "memory_dumps", "system_wer", "C:\\Windows", "startup|user_run|off|x"], loc)
    assert out["windows_temp"] == ("done", 0, "") and new.exists()
    assert out["memory_dumps"] == ("done", 50, "") and out["system_wer"] == ("done", 7, "")
    assert out["C:\\Windows"][0] == "failed" and out["startup|user_run|off|x"][0] == "failed"
    assert system.exists()
    monkeypatch.setattr(cleaning, "RECENT_SECONDS", -10)
    assert cleaning.perform_admin_tasks(["windows_temp"], loc)["windows_temp"] == ("done", 5, "")


def test_windows_tools_get_the_right_commands(loc, monkeypatch):
    """The real tools are not run here, because they would clean this PC."""
    calls = []
    monkeypatch.setattr(cleaning, "_run", lambda l, exe, *a, **k: calls.append((exe, *a)) or (0, ""))
    out = cleaning.perform_admin_tasks(["component_store", "delivery_optimization"], loc)
    assert {v[0] for v in out.values()} == {"done"}
    assert calls[0] == ("Dism.exe", "/Online", "/English", "/Cleanup-Image", "/StartComponentCleanup")
    monkeypatch.setattr(cleaning, "_restart_pending", lambda: True)
    assert cleaning.perform_admin_tasks(["wu_download"], loc)["wu_download"][0] == "skipped"


def test_admin_helper_process_answers(loc, tmp_path):
    answer = tmp_path / "answer.json"
    root = os.path.dirname(os.path.dirname(os.path.abspath(cleaning.__file__)))
    subprocess.run([sys.executable, "-m", "cleaner", "--admin-tasks", str(answer), "not-a-task"], cwd=root, check=True)
    assert json.loads(answer.read_text())["not-a-task"][0] == "failed"


def test_declined_admin_prompt_changes_nothing(loc, monkeypatch):
    def declined(*a, **k):
        raise winapi.ElevationDeclined("declined")
    monkeypatch.setattr(winapi, "is_admin", lambda: False)
    monkeypatch.setattr(winapi, "run_as_admin", declined)
    assert cleaning.clean([Item("g", "n", ADMIN, task="windows_temp")], loc)[0].status == "skipped"


def test_history_moves_to_the_new_name(tmp_path):
    old = make(tmp_path / core.OLD_NAME / "history.jsonl", 9).parent
    new = core._data_folder(str(tmp_path))
    assert new == str(tmp_path / "Jhokjhoke") and not old.exists()
    assert (P(new) / "history.jsonl").read_bytes() == b"x" * 9
    make(old / "history.jsonl", 3)  # an old copy of the app was opened again: never overwrite the newer history
    assert core._data_folder(str(tmp_path)) == new and old.exists()
    assert (P(new) / "history.jsonl").stat().st_size == 9


def test_history_stays_while_the_old_app_uses_it(tmp_path):
    log = make(tmp_path / core.OLD_NAME / "history.jsonl", 9)
    with open(log):
        assert core._data_folder(str(tmp_path)) == str(log.parent)


# ---------------------------------------------------------- startup, closing

@pytest.mark.desktop
def test_startup_switch_on_dummy_entry():
    name = "Jhokjhoke dummy test entry"
    approved = f"{startup.APPROVED}\\Run"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, startup.CV + r"\Run", 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, winreg.REG_SZ, "jhokjhoke-does-not-exist.exe")
    try:
        def find():
            return next(i for i in startup.list_items() if i.name == name)
        assert find().enabled
        startup.set_enabled(find(), False)
        assert not find().enabled
        startup.set_enabled(find(), True)
        assert find().enabled
    finally:
        for path in (startup.CV + r"\Run", approved):
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as k:
                try:
                    winreg.DeleteValue(k, name)
                except FileNotFoundError:
                    pass


def _dummy(code):
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    p.stdout.readline()
    procs = [psutil.Process(p.pid)] + psutil.Process(p.pid).children(recursive=True)
    return processes.AppUse("dummy", "", "dummy", procs=procs)


@pytest.mark.desktop
def test_close_politely_then_force():
    window = _dummy("import tkinter as t; r=t.Tk(); r.update(); print('up',flush=True); r.mainloop()")
    assert processes.close_politely(window) == []
    hidden = _dummy("import time; print('up',flush=True); time.sleep(60)")
    assert processes.close_politely(hidden)
    assert processes.force_close(hidden) == []


@pytest.mark.desktop
def test_windows_processes_are_protected():
    apps = {a.name.lower(): a for a in processes.list_apps() if a.protected}
    for name in ("explorer.exe", "lsass.exe", "csrss.exe"):
        assert name in apps
    with pytest.raises(PermissionError):
        processes.force_close(apps["explorer.exe"])


# -------------------------------------------------------------------- health

def healthy(**changes):
    facts = dict(cpu_load=10, memory_total=8 << 30, memory_percent=40, drive_total=100, drive_free=50, disks=[{"name": "SSD", "health": "Healthy"}],
                 uptime_days=1, last_update=datetime.now(), antivirus=[{"name": "AV", "on": True, "current": True}], crashes=0, device_errors=[])
    return health.Facts(**(facts | changes))


def test_healthy_pc():
    checks = health.evaluate(healthy())
    assert {c.status for c in checks} == {health.GOOD} and not any(c.advice for c in checks)
    assert health.summary(checks) == (health.GOOD, "Your PC looks healthy.")


@pytest.mark.parametrize("change,name,status", [
    ({"memory_percent": 90}, "Memory", health.ATTENTION), ({"drive_free": 3}, "Space on C:", health.PROBLEM),
    ({"disks": [{"name": "SSD", "health": "Warning"}]}, "Drive condition", health.PROBLEM),
    ({"antivirus": []}, "Antivirus", health.PROBLEM), ({"crashes": 1}, "Blue screens", health.ATTENTION),
    ({"restart_pending": True}, "Windows updates", health.ATTENTION), ({"device_errors": ["Webcam"]}, "Devices and drivers", health.ATTENTION),
    ({"battery_percent": 80, "battery_health": 30}, "Battery condition", health.PROBLEM),
    ({"disks": None}, "Drive condition", health.UNKNOWN), ({"crashes": None}, "Blue screens", health.UNKNOWN),
])
def test_health_findings_come_first(change, name, status):
    checks = health.evaluate(healthy(**change))
    assert (checks[0].name, checks[0].status) == (name, status)
    assert [c.status for c in checks[1:]] == [health.GOOD] * (len(checks) - 1)


def test_nothing_read_is_not_called_healthy():
    checks = {c.name: c.status for c in health.evaluate(health.Facts())}
    for name in ("Memory", "Drive condition", "Antivirus", "Windows updates", "Blue screens", "Devices and drivers"):
        assert checks[name] == health.UNKNOWN


def test_antivirus_and_battery_parsing():
    assert health.antivirus_state("a", 0x61000) == {"name": "a", "on": True, "current": True}
    assert health.antivirus_state("a", 0x60010) == {"name": "a", "on": False, "current": False}
    xml = """<R xmlns="x"><Batteries><Battery><DesignCapacity>50000</DesignCapacity><FullChargeCapacity>40000</FullChargeCapacity>
             <CycleCount>12</CycleCount></Battery></Batteries></R>"""
    assert health.parse_battery(xml) == (80.0, 12)
    assert health.parse_battery("<R/>") == (None, 0)


def test_live_numbers():
    sampler = health.Sampler()
    time.sleep(0.3)
    live = sampler.sample()
    assert len(live.cores) == psutil.cpu_count() and 0 <= live.free_cores <= len(live.cores) and live.ghz > 0


def test_speed_test_stops_at_its_data_limit(monkeypatch):
    monkeypatch.setattr(health, "_response_time", lambda: 5)
    monkeypatch.setattr(health, "_download", lambda m: m.add(5_000_000))
    monkeypatch.setattr(health, "_upload", lambda m: m.add(1_000_000))
    speed = health.speed_test()
    assert speed.used <= health.MAX_DOWN + health.MAX_UP + health.STREAMS * 6_000_000 and speed.down_mbps > 0


def test_speed_test_explains_too_many_tests(monkeypatch):
    def refused(*a):
        raise urllib.error.HTTPError("u", 429, "Too Many Requests", None, None)
    monkeypatch.setattr(health, "_response_time", lambda: 5)
    monkeypatch.setattr(health, "_open", refused)
    with pytest.raises(OSError, match="few minutes"):
        health.speed_test()


def test_speed_test_explains_no_internet(monkeypatch):
    def offline(*a):
        raise OSError("no route")
    monkeypatch.setattr(health, "_response_time", lambda: None)
    monkeypatch.setattr(health, "_open", offline)
    with pytest.raises(OSError, match="internet connection"):
        health.speed_test()
