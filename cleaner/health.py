"""Reads how healthy this PC is. Only reads, and only the speed test uses the internet."""
from __future__ import annotations

import ctypes
import json
import os
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from ctypes import wintypes as wt
from dataclasses import dataclass, field
from datetime import datetime

import psutil

from . import startup, winapi
from .core import human

GOOD, ATTENTION, PROBLEM, UNKNOWN = "Good", "Needs attention", "Problem", "Could not check"
ORDER = {PROBLEM: 0, ATTENTION: 1, UNKNOWN: 2, GOOD: 3}
FREE_CORE = 20  # a core under this percentage counts as free


@dataclass
class Check:
    name: str
    status: str
    detail: str
    advice: str = ""


# --------------------------------------------------------------- Live numbers

class CpuSpeed:
    """The real clock speed right now. Windows only publishes it as a performance counter."""

    def __init__(self):
        self.base = psutil.cpu_freq().max if psutil.cpu_freq() else 0
        self.pdh, self.query, self.counter = ctypes.WinDLL("pdh"), ctypes.c_void_p(), ctypes.c_void_p()
        self.ready = (self.pdh.PdhOpenQueryW(None, None, ctypes.byref(self.query)) == 0 and self.pdh.PdhAddEnglishCounterW(
            self.query, r"\Processor Information(_Total)\% Processor Performance", None, ctypes.byref(self.counter)) == 0)
        if self.ready:
            self.pdh.PdhCollectQueryData(self.query)

    def ghz(self) -> float:
        class Value(ctypes.Structure):
            _fields_ = [("status", wt.DWORD), ("number", ctypes.c_double)]
        value = Value()
        if self.ready and self.pdh.PdhCollectQueryData(self.query) == 0 and self.pdh.PdhGetFormattedCounterValue(
                self.counter, 0x200, None, ctypes.byref(value)) == 0 and value.number > 0:
            return self.base * value.number / 100 / 1000
        return self.base / 1000


@dataclass
class Live:
    cores: list[float]
    ghz: float
    base_ghz: float
    memory: object
    read: float                    # bytes per second
    write: float
    down: float
    up: float

    @property
    def cpu(self) -> float:
        return sum(self.cores) / len(self.cores) if self.cores else 0

    @property
    def free_cores(self) -> int:
        return sum(c < FREE_CORE for c in self.cores)


class Sampler:
    def __init__(self):
        self.speed = CpuSpeed()
        psutil.cpu_percent(percpu=True)
        self.last = self._counters()

    @staticmethod
    def _counters():
        disk, net = psutil.disk_io_counters(), psutil.net_io_counters()
        return (time.monotonic(), disk.read_bytes if disk else 0, disk.write_bytes if disk else 0, net.bytes_recv, net.bytes_sent)

    def sample(self) -> Live:
        now = self._counters()
        seconds = max(now[0] - self.last[0], 0.001)
        rates = [max(0, b - a) / seconds for a, b in zip(self.last[1:], now[1:])]
        self.last = now
        return Live(psutil.cpu_percent(percpu=True), self.speed.ghz(), self.speed.base / 1000, psutil.virtual_memory(), *rates)


# --------------------------------------------------------------------- Facts

@dataclass
class Facts:
    cpu_name: str = ""
    cores: int = 0
    threads: int = 0
    cpu_load: float | None = None
    memory_total: int = 0
    memory_percent: float | None = None
    top_app: str = ""
    drive: str = "C:"
    drive_total: int = 0
    drive_free: int = 0
    disks: list[dict] | None = None              # name, kind, health
    uptime_days: float = 0
    battery_percent: float | None = None         # None means there is no battery
    battery_health: float | None = None          # full charge now, as a share of when it was new
    battery_cycles: int = 0
    windows: str = ""
    last_update: datetime | None = None
    restart_pending: bool = False
    antivirus: list[dict] | None = None          # name, on, current
    crashes: int | None = None
    device_errors: list[str] | None = None
    startup_on: int = 0


SCRIPT = r"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'; $o = @{}
function Read-Fact($name, $code) { try { $o[$name] = & $code } catch { $o[$name] = $null } }
Read-Fact cpu { (Get-CimInstance Win32_Processor | Select-Object -First 1).Name.Trim() }
Read-Fact disks { ,@(Get-PhysicalDisk | ForEach-Object { @{ name = $_.FriendlyName; kind = "$($_.MediaType)"; health = "$($_.HealthStatus)" } }) }
Read-Fact windows { $w = Get-CimInstance Win32_OperatingSystem; "$($w.Caption -replace '^Microsoft ', '') (build $($w.BuildNumber))" }
Read-Fact update { $d = (Get-HotFix | Where-Object InstalledOn | Sort-Object InstalledOn | Select-Object -Last 1).InstalledOn; $d.ToString('yyyy-MM-dd') }
Read-Fact antivirus { ,@(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct | ForEach-Object { @{ name = $_.displayName; state = $_.productState } }) }
Read-Fact crashes { @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-WER-SystemErrorReporting'; Id = 1001; StartTime = (Get-Date).AddDays(-30) } -ErrorAction SilentlyContinue).Count }
Read-Fact devices { ,@(Get-CimInstance Win32_PnPEntity -Filter 'ConfigManagerErrorCode <> 0 AND ConfigManagerErrorCode <> 22 AND ConfigManagerErrorCode <> 45' | ForEach-Object { "$($_.Name)" }) }
$o | ConvertTo-Json -Depth 4 -Compress
"""


def _run(args: list[str], stop, timeout: float = 90) -> str:
    """Run a Windows tool without a window. It ends early if the app is closing."""
    system = os.path.join(winapi.known_folder("windows"), "System32")
    with tempfile.TemporaryFile() as out:
        p = subprocess.Popen([os.path.join(system, args[0]), *args[1:]], stdout=out, stderr=subprocess.DEVNULL,
                             stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        end = time.monotonic() + timeout
        while p.poll() is None:
            if stop() or time.monotonic() > end:
                p.kill()
                p.wait()
                break
            time.sleep(0.05)
        out.seek(0)
        return out.read().decode("utf-8", "replace")


def antivirus_state(name: str, state: int) -> dict:
    return {"name": name, "on": state & 0xF000 == 0x1000, "current": state & 0xF0 == 0}


def parse_battery(xml: str) -> tuple[float | None, int]:
    """(share of the original capacity, charge cycles) from a Windows battery report."""
    design = full = cycles = 0
    for node in ET.fromstring(xml).iter():
        tag, text = node.tag.rsplit("}", 1)[-1], (node.text or "").strip()
        if tag == "Battery":
            values = {c.tag.rsplit("}", 1)[-1]: (c.text or "").strip() for c in node}
            number = {k: int(v) for k, v in values.items() if v.isdigit()}
            design += number.get("DesignCapacity", 0)
            full += number.get("FullChargeCapacity", 0)
            cycles = max(cycles, number.get("CycleCount", 0))
    return (min(100.0, full / design * 100) if design and full else None), cycles


def _battery(stop) -> tuple[float | None, int]:
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "battery.xml")
        _run(["powercfg.exe", "/batteryreport", "/xml", "/output", path], stop, 30)
        try:
            with open(path, encoding="utf-8-sig") as f:
                return parse_battery(f.read())
        except (OSError, ET.ParseError, ValueError):
            return None, 0


def gather(progress=lambda text: None, stop=lambda: False) -> Facts:
    from .cleaning import _restart_pending
    from .processes import list_apps
    progress("Measuring the processor and memory")
    drive = os.path.splitdrive(winapi.known_folder("windows"))[0]
    space, memory = psutil.disk_usage(drive + "\\"), psutil.virtual_memory()
    f = Facts(cores=psutil.cpu_count(logical=False) or 0, threads=psutil.cpu_count() or 0, cpu_load=psutil.cpu_percent(interval=2),
              memory_total=memory.total, memory_percent=memory.percent, drive=drive, drive_total=space.total, drive_free=space.free,
              uptime_days=(time.time() - psutil.boot_time()) / 86400, restart_pending=_restart_pending(),
              startup_on=sum(i.enabled for i in startup.list_items()))
    f.top_app = next((f"{a.title} ({human(a.memory)})" for a in list_apps() if not a.protected), "")
    battery = psutil.sensors_battery()
    if battery:
        progress("Reading the battery")
        f.battery_percent = battery.percent
        f.battery_health, f.battery_cycles = _battery(stop)
    progress("Asking Windows about drives, updates and security")
    text = _run(["WindowsPowerShell\\v1.0\\powershell.exe", "-NoProfile", "-NonInteractive", "-Command", SCRIPT], stop)
    try:
        o = json.loads(text)
    except ValueError:
        return f
    f.cpu_name, f.windows = o.get("cpu") or "", o.get("windows") or ""
    f.disks, f.crashes, f.device_errors = o.get("disks"), o.get("crashes"), o.get("devices")
    f.last_update = datetime.fromisoformat(o["update"]) if o.get("update") else None
    if o.get("antivirus") is not None:
        f.antivirus = [antivirus_state(a["name"], a["state"]) for a in o["antivirus"]]
    return f


# ------------------------------------------------------------------ Judgement

def evaluate(f: Facts) -> list[Check]:
    """Turn the facts into plain results, worst first. Something unread is never called good."""
    out: list[Check] = []

    def add(name, status, detail, advice=""):
        out.append(Check(name, status, detail, "" if status == GOOD else advice))

    if f.cpu_load is None:
        add("Processor", UNKNOWN, "Windows did not report the load.")
    else:
        add("Processor", ATTENTION if f.cpu_load > 85 else GOOD, f"{f.cpu_load:.0f}% busy during the check.",
            "Something is keeping the processor busy. Check the Memory page for apps you don't need.")
    if f.memory_percent is None:
        add("Memory", UNKNOWN, "Windows did not report memory use.")
    else:
        add("Memory", PROBLEM if f.memory_percent > 95 else ATTENTION if f.memory_percent > 85 else GOOD,
            f"{f.memory_percent:.0f}% of {human(f.memory_total)} in use.",
            "Close apps you don't need on the Memory page." + (f" The biggest is {f.top_app}." if f.top_app else ""))
    free = f.drive_free / f.drive_total * 100 if f.drive_total else 0
    add(f"Space on {f.drive}", PROBLEM if free < 5 else ATTENTION if free < 15 else GOOD,
        f"{human(f.drive_free)} free of {human(f.drive_total)} ({free:.0f}%).", "Free some space on the Clean up page. Windows runs best with 15% or more free.")
    if not f.disks:
        add("Drive condition", UNKNOWN, "Windows did not report it.")
    else:
        bad = [d for d in f.disks if d["health"] != "Healthy"]
        add("Drive condition", PROBLEM if bad else GOOD,
            ", ".join(f"{d['name']}: {d['health']}" for d in bad or f.disks) + ".", "Back up your files now, then have the drive checked or replaced.")
    if f.antivirus is None:
        add("Antivirus", UNKNOWN, "Windows did not report it.")
    else:
        on = [a for a in f.antivirus if a["on"]]
        old = on and not any(a["current"] for a in on)
        add("Antivirus", PROBLEM if not on else ATTENTION if old else GOOD,
            f"{', '.join(a['name'] for a in on)} is on{' but out of date' if old else ''}." if on else "No antivirus is on.",
            "Update your antivirus." if old else "Open Windows Security and turn on protection.")
    if f.last_update is None:
        add("Windows updates", UNKNOWN, "Windows did not report the last update.", "Check Settings > Windows Update.")
    else:
        days = (datetime.now() - f.last_update).days
        add("Windows updates", ATTENTION if days > 45 or f.restart_pending else GOOD,
            f"Last update on {f.last_update:%Y-%m-%d}." + (" A restart is needed to finish an update." if f.restart_pending else ""),
            "Restart Windows to finish the update." if f.restart_pending else "Check for updates in Settings > Windows Update.")
    add("Time since restart", ATTENTION if f.uptime_days > 14 else GOOD, f"{f.uptime_days:.0f} days." if f.uptime_days >= 1 else "Less than a day.",
        "Choose Restart in the Start menu. Shut down does not fully restart Windows.")
    if f.crashes is None:
        add("Blue screens", UNKNOWN, "The Windows event log could not be read.")
    else:
        add("Blue screens", PROBLEM if f.crashes >= 3 else ATTENTION if f.crashes else GOOD, f"{f.crashes or 'None'} in the last 30 days.",
            "Install driver and Windows updates. If it keeps happening, have the memory and drive tested.")
    if f.device_errors is None:
        add("Devices and drivers", UNKNOWN, "Windows did not report them.")
    else:
        n = len(f.device_errors)
        names = ", ".join(x or "Unknown device" for x in f.device_errors[:3])
        add("Devices and drivers", ATTENTION if n else GOOD, f"{n} with an error: {names}{' and more' if n > 3 else ''}." if n else "No errors.",
            "Open Device Manager and update the driver of the marked device.")
    add("Startup apps", ATTENTION if f.startup_on > 12 else GOOD, f"{f.startup_on} start with Windows.", "Turn off the ones you don't need on the Startup apps page.")
    if f.battery_percent is not None:
        if f.battery_health is None:
            add("Battery condition", UNKNOWN, "Windows did not report its capacity.")
        else:
            cycles = f" after {f.battery_cycles} charge cycles" if f.battery_cycles else ""
            add("Battery condition", PROBLEM if f.battery_health < 40 else ATTENTION if f.battery_health < 70 else GOOD,
                f"Holds {f.battery_health:.0f}% of what it did when new{cycles}.", "It runs out faster than it used to. Consider replacing it.")
    return sorted(out, key=lambda c: ORDER[c.status])


def summary(checks: list[Check]) -> tuple[str, str]:
    """(worst status, one line about the whole PC)"""
    count = {s: sum(c.status == s for c in checks) for s in ORDER}
    unread = f" {count[UNKNOWN]} could not be checked." if count[UNKNOWN] else ""
    if count[PROBLEM]:
        more = f" and {count[ATTENTION]} smaller one{'s' if count[ATTENTION] != 1 else ''}" if count[ATTENTION] else ""
        return PROBLEM, f"Your PC has {count[PROBLEM]} problem{'s' if count[PROBLEM] != 1 else ''}{more} to look at.{unread}"
    if count[ATTENTION]:
        return ATTENTION, f"Your PC is mostly fine. {count[ATTENTION]} thing{'s need' if count[ATTENTION] != 1 else ' needs'} attention.{unread}"
    return GOOD, f"Your PC looks healthy.{unread}"


# ----------------------------------------------------------------- Speed test

SERVER = "speed.cloudflare.com"
HOST = "https://" + SERVER
STREAMS, CHUNK = 4, 10_000_000
SECONDS, MAX_DOWN, MAX_UP = 8, 60_000_000, 30_000_000


@dataclass
class Speed:
    ping_ms: float | None = None   # None when it could not be measured, such as behind a proxy
    down_mbps: float = 0
    up_mbps: float = 0
    used: int = 0


def _open(path: str, data=None, length: int = 0):
    headers = {"User-Agent": "C-Drive-Cleaner"}
    if data is not None:
        headers |= {"Content-Type": "application/octet-stream", "Content-Length": str(length)}
    return urllib.request.urlopen(urllib.request.Request(HOST + path, data=data, headers=headers), timeout=10)


@dataclass
class _Meter:
    limit: int
    stop: object
    total: int = 0
    last: float = 0                # when the newest data arrived
    began: float = field(default_factory=time.monotonic)
    lock: threading.Lock = field(default_factory=threading.Lock)
    error: Exception | None = None

    def add(self, n: int):
        with self.lock:
            self.total += n
            self.last = time.monotonic()

    def over(self) -> bool:
        return self.stop() or self.total >= self.limit or time.monotonic() - self.began >= SECONDS

    def run(self, job) -> float:
        def safe():
            try:
                while not self.over():
                    job(self)
            except OSError as e:
                self.error = e
        threads = [threading.Thread(target=safe, daemon=True) for _ in range(STREAMS)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        if self.error and not self.total:
            raise self.error
        return self.total * 8 / 1e6 / max(self.last - self.began, 0.001)


def _download(meter: _Meter):
    with _open(f"/__down?bytes={CHUNK}") as r:
        while not meter.over():
            data = r.read(65536)
            if not data:
                break
            meter.add(len(data))


def _upload(meter: _Meter):
    size, block = 1_000_000, bytes(65536)

    def body():
        left = size
        while left:
            part = block[:left]
            left -= len(part)
            yield part
    _open("/__up", body(), size).close()
    meter.add(size)  # counted once the server has all of it


def _response_time() -> float | None:
    """Milliseconds for one trip to the server and back: the time to open a plain connection."""
    try:
        address = socket.getaddrinfo(SERVER, 443, type=socket.SOCK_STREAM)[0]
        times = []
        for _ in range(5):
            with socket.socket(address[0], address[1]) as s:
                s.settimeout(3)
                start = time.perf_counter()
                s.connect(address[4])
                times.append((time.perf_counter() - start) * 1000)
        return min(times)
    except OSError:
        return None


def speed_test(progress=lambda text: None, stop=lambda: False) -> Speed:
    """Measures with Cloudflare's public speed test. Sends only empty test data."""
    result = Speed()
    try:
        progress("Measuring the response time")
        result.ping_ms = _response_time()
        progress("Measuring the download speed")
        down = _Meter(MAX_DOWN, stop)
        result.down_mbps = down.run(_download)
        progress("Measuring the upload speed")
        up = _Meter(MAX_UP, stop)
        result.up_mbps = up.run(_upload)
        result.used = down.total + up.total
        return result
    except urllib.error.HTTPError as e:
        raise OSError("The speed test server is limiting repeated tests. Try again in a few minutes." if e.code in (403, 429)
                      else f"The speed test server had a problem ({e.code}). Try again later.") from e
    except OSError as e:
        raise OSError("The speed test could not reach its server. Check your internet connection, or a firewall may block it.") from e
