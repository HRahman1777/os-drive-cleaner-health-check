"""PC health: live numbers, an overall result with advice, and an internet speed test."""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QProgressBar, QPushButton, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget)

from .. import health
from ..core import human
from . import mac
from .common import Page, Worker

TONE = {health.GOOD: "good", health.ATTENTION: "warn", health.PROBLEM: "bad", health.UNKNOWN: "muted"}


def label(text: str = "", name: str = "", wrap: bool = False) -> QLabel:
    w = QLabel(text)
    w.setObjectName(name)
    w.setWordWrap(wrap)
    return w


class Dot(QWidget):
    def __init__(self, size: int = 12):
        super().__init__()
        self.status = health.UNKNOWN
        self.setFixedSize(size, size)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(mac.colors()[TONE[self.status]]))
        p.drawEllipse(self.rect())


class CoreBars(QWidget):
    """One upright bar for each logical core."""

    def __init__(self):
        super().__init__()
        self.values: list[float] = []
        self.setFixedHeight(44)

    def show_values(self, values: list[float]):
        self.values = values
        self.setToolTip("\n".join(f"Core {i + 1}: {v:.0f}%" for i, v in enumerate(values)))
        self.update()

    def paintEvent(self, _):
        if not self.values:
            return
        p, c = QPainter(self), mac.colors()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        step = self.width() / len(self.values)
        width, radius = max(2.0, min(step * 0.7, 22)), min(4.0, step / 4)
        for i, value in enumerate(self.values):
            p.setBrush(QColor(c["track"]))
            p.drawRoundedRect(QRectF(i * step, 0, width, self.height()), radius, radius)
            tall = max(3.0, self.height() * value / 100)
            p.setBrush(QColor(c["warn"] if value > 85 else c["accent"]))
            p.drawRoundedRect(QRectF(i * step, self.height() - tall, width, tall), radius, radius)


class Card(QFrame):
    def __init__(self, title: str):
        super().__init__()
        self.setObjectName("card")
        self.setMinimumHeight(150)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(16, 12, 16, 14)
        self.box.setSpacing(6)
        self.big, self.small = label("…", "big"), label("", "small", True)
        self.small.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.box.addWidget(label(title, "cardtitle"))
        self.box.addWidget(self.big)

    def finish(self, *extra: QWidget) -> "Card":
        for w in extra:
            self.box.addWidget(w)
        self.box.addWidget(self.small, 1)
        return self


def bar() -> QProgressBar:
    b = QProgressBar()
    b.setRange(0, 100)
    b.setTextVisible(False)
    return b


class HealthPage(Page):
    def __init__(self):
        super().__init__("PC health", "How this PC is doing right now, and what would help. This page only reads and changes nothing.")
        self.sampler: health.Sampler | None = None
        self.facts: health.Facts | None = None
        self.speed_worker: Worker | None = None
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.tick)

        inside = QWidget()
        inside.setObjectName("scrolled")
        column = QVBoxLayout(inside)
        column.setContentsMargins(0, 0, 10, 0)
        column.setSpacing(14)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(inside)
        scroll.viewport().setAutoFillBackground(False)
        self.box.addWidget(scroll, 1)

        banner = QFrame()
        banner.setObjectName("card")
        row = QHBoxLayout(banner)
        row.setContentsMargins(16, 12, 14, 12)
        row.setSpacing(12)
        self.dot, self.verdict, self.when = Dot(18), label("Checking your PC…", "big", True), label("", "small")
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addWidget(self.verdict)
        words.addWidget(self.when)
        self.check_button = QPushButton("Check again")
        self.check_button.clicked.connect(self.check)
        row.addWidget(self.dot)
        row.addLayout(words, 1)
        row.addWidget(self.check_button)
        column.addWidget(banner)

        self.cores, self.memory_bar, self.drive_bar, self.battery_bar = CoreBars(), bar(), bar(), bar()
        self.cpu, self.memory = Card("PROCESSOR").finish(self.cores), Card("MEMORY").finish(self.memory_bar)
        self.drive, self.battery = Card("DRIVE").finish(self.drive_bar), Card("BATTERY").finish(self.battery_bar)
        self.speed_button = QPushButton("Test internet speed")
        self.speed_button.setObjectName("primary")
        self.speed_button.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.speed_button.clicked.connect(self.test_speed)
        self.net, self.system = Card("INTERNET").finish(self.speed_button), Card("THIS PC").finish()
        self.net.big.setText("Not tested yet")
        self.net_note = "Contacts Cloudflare and uses up to about 100 MB."
        grid = QGridLayout()
        grid.setSpacing(12)
        for i, card in enumerate((self.cpu, self.memory, self.drive, self.net, self.battery, self.system)):
            grid.addWidget(card, i // 3, i % 3)
            grid.setColumnStretch(i % 3, 1)
        column.addLayout(grid)

        results = QFrame()
        results.setObjectName("card")
        self.results = QVBoxLayout(results)
        self.results.setContentsMargins(16, 8, 16, 8)
        self.results.setSpacing(0)
        self.results.addWidget(label("The results appear here in about half a minute.", "small"))
        column.addWidget(results)
        column.addStretch(1)

    # --------------------------------------------------------------- live

    def opened(self):
        if not self.sampler:
            self.sampler = health.Sampler()
        self.timer.start()
        if not self.facts:
            self.check()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if self.sampler:
            self.timer.start()

    def tick(self):
        now = self.sampler.sample()
        self.cpu.big.setText(f"{now.ghz:.2f} GHz")
        self.cores.show_values(now.cores)
        self.cpu.small.setText(f"{now.cpu:.0f}% busy. {now.free_cores} of {len(now.cores)} logical cores are free.")
        self.memory.big.setText(f"{human(now.memory.available)} free")
        self.memory_bar.setValue(round(now.memory.percent))
        self.memory.small.setText(f"{human(now.memory.total - now.memory.available)} of {human(now.memory.total)} in use ({now.memory.percent:.0f}%).")
        if self.facts:
            self.drive.small.setText(f"{self.drive_text}\nReading {human(now.read)}/s, writing {human(now.write)}/s")
        self.net.small.setText(f"{self.net_note}\nNow: {human(now.down)}/s down, {human(now.up)}/s up")

    # -------------------------------------------------------------- checks

    def check(self):
        if self.start(health.gather, self.checked, self.failed, self.when.setText):
            self.check_button.setEnabled(False)
            self.verdict.setText("Checking your PC…")

    def failed(self, message: str):
        self.check_button.setEnabled(True)
        self.verdict.setText("The check did not finish.")
        self.when.setText(message)

    def checked(self, f: health.Facts):
        if self.worker.cancelled:
            return
        self.facts = f
        checks = health.evaluate(f)
        self.dot.status, text = health.summary(checks)
        self.dot.update()
        self.verdict.setText(text)
        self.when.setText(f"Checked at {datetime.now():%H:%M}")
        self.check_button.setEnabled(True)

        used = 100 - f.drive_free / f.drive_total * 100 if f.drive_total else 0
        self.drive.big.setText(f"{human(f.drive_free)} free")
        self.drive_bar.setValue(round(used))
        self.drive_text = f"{f.drive} {used:.0f}% full. " + ("; ".join(f"{d['name']}, {d['health'].lower()}" for d in f.disks or []) or "Condition unknown")
        self.drive.small.setText(self.drive_text)
        self.battery_bar.setVisible(f.battery_percent is not None)
        if f.battery_percent is None:
            self.battery.big.setText("No battery")
            self.battery.small.setText("This PC runs on mains power.")
        else:
            self.battery.big.setText(f"{f.battery_percent:.0f}% charged")
            self.battery_bar.setValue(round(f.battery_percent))
            self.battery.small.setText(f"Holds {f.battery_health:.0f}% of what it did when new." if f.battery_health else "Its condition is unknown.")
        days, hours = int(f.uptime_days), int(f.uptime_days % 1 * 24)
        self.system.big.setText(f"On for {f'{days} d ' if days else ''}{hours} h")
        self.system.small.setText("\n".join(x for x in (f.windows, f.cpu_name, f"{f.cores} cores, {f.threads} logical cores") if x))
        self.show_results(checks)

    def show_results(self, checks: list[health.Check]):
        while self.results.count():
            self.results.takeAt(0).widget().deleteLater()
        for check in checks:
            line = QWidget()
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 8, 0, 8)
            row.setSpacing(12)
            dot = Dot()
            dot.status = check.status
            name = label(check.name, "name")
            name.setFixedWidth(150)
            words = QVBoxLayout()
            words.setSpacing(2)
            words.addWidget(label(check.detail, "", True))
            if check.advice:
                words.addWidget(label(check.advice, "small", True))
            row.addWidget(dot, 0, Qt.AlignVCenter)
            row.addWidget(name)
            row.addLayout(words, 1)
            row.addWidget(label(check.status, "small"))
            self.results.addWidget(line)

    # ---------------------------------------------------------- speed test

    def test_speed(self):
        if self.speed_worker and self.speed_worker.isRunning():
            return
        self.speed_button.setEnabled(False)
        self.net.big.setText("Testing…")
        self.speed_worker = Worker(health.speed_test, self)
        self.speed_worker.progress.connect(self.note)
        self.speed_worker.result.connect(self.speed_done)
        self.speed_worker.error.connect(self.speed_failed)
        self.speed_worker.start()

    def note(self, text: str):
        self.net_note = text
        self.net.small.setText(text)

    def speed_done(self, s: health.Speed):
        self.speed_button.setEnabled(True)
        self.speed_button.setText("Test again")
        self.net.big.setText(f"↓ {s.down_mbps:.0f}  ↑ {s.up_mbps:.0f} Mbps")
        delay = f"Response time {s.ping_ms:.0f} ms. " if s.ping_ms is not None else ""
        self.note(f"{delay}Tested at {datetime.now():%H:%M}, used {human(s.used)}.")

    def speed_failed(self, message: str):
        self.speed_button.setEnabled(True)
        self.net.big.setText("Test failed")
        self.note(message)

    def cancel(self):
        super().cancel()
        if self.speed_worker and self.speed_worker.isRunning():
            self.speed_worker.cancelled = True
            self.speed_worker.wait(15000)
