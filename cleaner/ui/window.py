from __future__ import annotations

import sys

import psutil
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox, QProgressBar,
                               QPushButton, QStackedWidget, QVBoxLayout, QWidget)

from .. import junk, leftovers, winapi
from ..cleaning import app_command
from ..core import APP_NAME, BANGLA_NAME, Locations, human
from . import mac
from .clean_page import CleanPage
from .health_page import HealthPage
from .other_pages import HistoryPage, LargePage, MemoryPage, StartupPage


def app_icon() -> QIcon:
    pix = QPixmap(256, 256)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#2563eb"))
    p.drawRoundedRect(QRectF(8, 8, 240, 240), 52, 52)
    p.setBrush(QColor("white"))
    p.drawRoundedRect(QRectF(48, 92, 160, 72), 14, 14)
    p.setBrush(QColor("#2563eb"))
    p.drawRoundedRect(QRectF(66, 120, 70, 16), 8, 8)
    p.setBrush(QColor("#22c55e"))
    p.drawEllipse(QRectF(166, 116, 24, 24))
    p.end()
    return QIcon(pix)


class Window(mac.MacWindow):
    def __init__(self):
        super().__init__()
        self.loc = Locations.real()
        self.setWindowTitle(APP_NAME + (" (administrator)" if winapi.is_admin() else ""))
        self.resize(1120, 760)
        self.setMinimumSize(860, 560)
        self.junk_page = CleanPage("Clean up", "Temporary files, caches, crash reports, the Recycle Bin and Windows Update leftovers.",
                                   junk.GROUPS, junk.scan, self.loc, True)
        self.left_page = CleanPage("App leftovers", "Data folders that match no installed or running app. These are guesses from the folder name, "
                                   "so check each one. They move to the Recycle Bin.", leftovers.GROUPS, leftovers.scan, self.loc, False)
        self.pages = [("Clean up", self.junk_page), ("App leftovers", self.left_page), ("PC health", HealthPage()),
                      ("Memory", MemoryPage()),
                      ("Startup apps", StartupPage()), ("Large files", LargePage(self.loc.drive)), ("History", HistoryPage())]
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setIconSize(mac.NAV_ICON_SIZE)
        self.stack = QStackedWidget()
        for name, page in self.pages:
            self.nav.addItem(QListWidgetItem(mac.nav_icon(*mac.NAV_ICONS[name]), name))
            page.setObjectName("page")
            page.setAttribute(Qt.WA_StyledBackground)
            self.stack.addWidget(page)
        self.nav.currentRowChanged.connect(self.show_page)
        for page in (self.junk_page, self.left_page):
            page.cleaned.connect(self.update_drive)

        self.drive_text = QLabel()
        self.drive_bar = QProgressBar()
        self.drive_bar.setTextVisible(False)
        side = QWidget()
        side.setObjectName("side")
        side.setFixedWidth(224)
        side.setAttribute(Qt.WA_StyledBackground)
        column = QVBoxLayout(side)
        column.setContentsMargins(0, 12, 0, 16)
        column.setSpacing(14)
        lights = QHBoxLayout()
        lights.setContentsMargins(14, 0, 0, 0)
        lights.addWidget(mac.TrafficLights(self))
        lights.addStretch(1)
        column.addLayout(lights)
        column.addWidget(self.nav, 1)
        foot = QVBoxLayout()
        foot.setContentsMargins(18, 0, 18, 0)
        foot.setSpacing(8)
        foot.addWidget(self.drive_text)
        foot.addWidget(self.drive_bar)
        if not winapi.is_admin():
            admin = QPushButton("Restart as administrator")
            admin.setToolTip("Lets the app measure Windows folders and remove leftovers in ProgramData.")
            admin.clicked.connect(self.restart_as_admin)
            foot.addWidget(admin)
        brand = QLabel(f"{APP_NAME}  {BANGLA_NAME}")
        brand.setObjectName("brand")
        brand.setAlignment(Qt.AlignCenter)
        foot.addWidget(brand)
        credit = QLabel("Developed by Hasibur Rahman\nand Claude")
        credit.setObjectName("credit")
        credit.setAlignment(Qt.AlignCenter)
        foot.addWidget(credit)
        column.addLayout(foot)
        body = QWidget()
        body.setObjectName("body")
        row = QHBoxLayout(body)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(side)
        row.addWidget(self.stack, 1)
        self.setCentralWidget(body)
        self.update_drive()
        self.nav.setCurrentRow(0)

    def show_page(self, index: int):
        self.stack.setCurrentIndex(index)
        self.pages[index][1].opened()

    def update_drive(self):
        use = psutil.disk_usage(self.loc.drive)
        self.drive_text.setText(f"{self.loc.drive[:2]} {human(use.free)} free of {human(use.total)}")
        self.drive_bar.setRange(0, 100)
        self.drive_bar.setValue(round(use.used / use.total * 100))

    def restart_as_admin(self):
        exe, args, cwd = app_command()
        try:
            winapi.run_as_admin(exe, args, cwd, wait=False)
        except winapi.ElevationDeclined:
            return
        except OSError as e:
            QMessageBox.warning(self, "Could not restart", str(e))
            return
        self.close()

    def closeEvent(self, event):
        for page in (self.junk_page, self.left_page):
            if page.busy and page.status.text().startswith("Cleaning"):
                QMessageBox.information(self, "Still cleaning", "Wait until the cleaning has finished.")
                event.ignore()
                return
        for _, page in self.pages:
            page.cancel()
        for _, page in self.pages:
            if page.worker:
                page.worker.wait(15000)
        event.accept()


def run() -> int:
    app = QApplication(sys.argv)
    app.setStyle(mac.MacStyle())
    app.setApplicationName(APP_NAME)
    mac.apply_theme(app)
    app.styleHints().colorSchemeChanged.connect(lambda _: mac.apply_theme(app))
    look = mac.DialogLook()
    app.installEventFilter(look)
    app.setWindowIcon(app_icon())
    window = Window()
    window.show()
    return app.exec()
