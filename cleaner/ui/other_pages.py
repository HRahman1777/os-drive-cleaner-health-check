"""Memory, startup, large files and history pages."""
from __future__ import annotations

import os
from datetime import datetime

import psutil
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton, QTabWidget,
                               QTreeWidget)

from .. import largefiles, processes, startup, winapi
from ..core import age_text, human, log, log_path, read_log
from .common import DATA_ROLE, SORT_ROLE, Page, Row


def make_tree(headers: list[str], widths: list[int], stretch: int = 0) -> QTreeWidget:
    tree = QTreeWidget()
    tree.setHeaderLabels(headers)
    tree.setRootIsDecorated(False)
    tree.setAlternatingRowColors(True)
    tree.setUniformRowHeights(True)
    tree.setSortingEnabled(True)
    tree.header().setStretchLastSection(False)
    for i, w in enumerate(widths):
        tree.setColumnWidth(i, w)
    tree.header().setSectionResizeMode(stretch, QHeaderView.Stretch)
    return tree


def size_cell(row: Row, column: int, size: int):
    row.setText(column, human(size))
    row.setData(column, SORT_ROLE, float(size))
    row.setTextAlignment(column, Qt.AlignRight | Qt.AlignVCenter)


class MemoryPage(Page):
    def __init__(self):
        super().__init__("Memory", "Which apps use your RAM right now. Closing an app you don't need is the real way to free memory. "
                                   "Windows' own processes are shown but can't be closed here.")
        self.summary = QLabel()
        self.summary.setObjectName("total")
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh)
        top = QHBoxLayout()
        top.addWidget(self.summary, 1)
        top.addWidget(self.refresh_button)
        self.box.addLayout(top)
        self.tree = make_tree(["App", "Memory", "Processes", "Status"], [300, 110, 90, 260])
        self.tree.sortByColumn(1, Qt.DescendingOrder)
        self.tree.currentItemChanged.connect(self.selection_changed)
        self.box.addWidget(self.tree, 1)
        self.close_button = QPushButton("Close app…")
        self.close_button.setObjectName("danger")
        self.close_button.setEnabled(False)
        self.close_button.clicked.connect(self.close_app)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(self.close_button)
        self.box.addLayout(bottom)

    def opened(self):
        self.refresh()

    def refresh(self):
        self.start(lambda progress, stop: processes.list_apps(), self.fill, self.failed)

    def failed(self, message):
        self.summary.setText(message)

    def fill(self, apps):
        memory = psutil.virtual_memory()
        self.summary.setText(f"{human(memory.total - memory.available)} of {human(memory.total)} in use ({memory.percent:.0f}%)")
        current = self.selected()
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        for app in apps:
            row = Row([app.title, "", str(len(app.procs)), app.protected or "Can be closed"])
            size_cell(row, 1, app.memory)
            row.setData(2, SORT_ROLE, float(len(app.procs)))
            row.setData(0, DATA_ROLE, app)
            row.setToolTip(0, app.exe or app.name)
            self.tree.addTopLevelItem(row)
            if current and (app.name, app.protected) == (current.name, current.protected):
                self.tree.setCurrentItem(row)
        self.tree.setSortingEnabled(True)
        self.selection_changed()

    def selected(self):
        row = self.tree.currentItem()
        return row.data(0, DATA_ROLE) if row else None

    def selection_changed(self, *_):
        app = self.selected()
        self.close_button.setEnabled(bool(app and not app.protected))

    def close_app(self):
        app = self.selected()
        if not app or app.protected or self.busy:
            return
        if QMessageBox.question(self, "Close app?", f"Close {app.title} ({human(app.memory)})?\n\nSave your work in it first.",
                                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
            return
        self.summary.setText(f"Closing {app.title}…")
        self.start(lambda progress, stop: processes.close_politely(app), lambda left: self.closed(app, left, False), self.failed)

    def closed(self, app, left, forced):
        # The worker is just ending, so carry on once it has.
        QTimer.singleShot(150, lambda: self.after_close(app, left, forced))

    def after_close(self, app, left, forced):
        if left and not forced:
            answer = QMessageBox.warning(
                self, "Still running", f"{app.title} did not close by itself. It may be waiting for you to save, or run in the background."
                "\n\nEnd it now? Unsaved work in it will be lost.", QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
            if answer == QMessageBox.Yes:
                self.start(lambda progress, stop: processes.force_close(app), lambda rest: self.closed(app, rest, True), self.failed)
                return
            log("Close app", app.title, "skipped", 0, "Still running.")
        elif left:
            log("Close app", app.title, "failed", 0, "Windows did not allow it.")
            QMessageBox.information(self, "Could not close it", f"Windows did not allow {app.title} to be closed.")
        else:
            log("End app" if forced else "Close app", app.title, "done")
        self.refresh()


class StartupPage(Page):
    def __init__(self):
        super().__init__("Startup apps", "Apps that start with Windows. Turning one off does not remove the app, and you can turn it on again at any time. "
                                         "This is the same switch that Task Manager uses.")
        self.tree = make_tree(["App", "Starts", "For", "Command"], [280, 90, 90, 300], stretch=3)
        self.tree.currentItemChanged.connect(self.selection_changed)
        self.box.addWidget(self.tree, 1)
        self.toggle_button = QPushButton("Turn off")
        self.toggle_button.setObjectName("primary")
        self.toggle_button.setEnabled(False)
        self.toggle_button.clicked.connect(self.toggle)
        self.message = QLabel()
        self.message.setObjectName("muted")
        bottom = QHBoxLayout()
        bottom.addWidget(self.message, 1)
        bottom.addWidget(self.toggle_button)
        self.box.addLayout(bottom)

    def opened(self):
        self.refresh()

    def refresh(self):
        current = self.selected()
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        for item in startup.list_items():
            state = ("On" if item.enabled else "Off") if item.changeable else "Set by policy"
            row = Row([item.name, state, item.scope, item.command])
            row.setData(0, DATA_ROLE, item)
            row.setToolTip(3, item.command)
            self.tree.addTopLevelItem(row)
            if current and (item.source, item.name) == (current.source, current.name):
                self.tree.setCurrentItem(row)
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(1, Qt.DescendingOrder)
        self.selection_changed()

    def selected(self):
        row = self.tree.currentItem()
        return row.data(0, DATA_ROLE) if row else None

    def selection_changed(self, *_):
        item = self.selected()
        self.toggle_button.setEnabled(bool(item and item.changeable))
        self.toggle_button.setText("Turn on" if item and not item.enabled else "Turn off")
        self.message.setText("Windows will ask for administrator rights, because this one applies to all users."
                             if item and item.needs_admin and not winapi.is_admin() else "")

    def toggle(self):
        item = self.selected()
        if not item or self.busy:
            return
        if item.security and item.enabled and QMessageBox.warning(
                self, "Security software", f"{item.name} looks like security or VPN software. Turning it off can leave this PC less protected, "
                "and on a work PC it may break company rules.\n\nTurn it off anyway?",
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
            return
        wanted = not item.enabled
        self.toggle_button.setEnabled(False)

        def done(_):
            log("Turn on startup app" if wanted else "Turn off startup app", item.name, "done")
            self.refresh()

        def failed(message):
            log("Turn on startup app" if wanted else "Turn off startup app", item.name, "failed", 0, message)
            self.refresh()
            self.message.setText(message)

        self.start(lambda progress, stop: startup.set_enabled(item, wanted), done, failed)


class LargePage(Page):
    def __init__(self, system_drive: str):
        super().__init__("Large files", "The biggest files and folders on a drive, for you to review. This page never deletes anything. "
                                        "Open one in Explorer to decide what to do with it.")
        self.drives = QComboBox()
        for part in psutil.disk_partitions():
            if "fixed" in part.opts:
                self.drives.addItem(part.mountpoint)
        self.drives.setCurrentText(system_drive)
        self.scan_button = QPushButton("Scan drive")
        self.scan_button.setObjectName("primary")
        self.scan_button.clicked.connect(self.toggle)
        self.status = QLabel("Reading a whole drive takes a minute or more.")
        self.status.setObjectName("muted")
        top = QHBoxLayout()
        top.addWidget(self.drives)
        top.addWidget(self.scan_button)
        top.addWidget(self.status, 1)
        self.box.addLayout(top)
        self.files = make_tree(["File", "Size", "Last changed"], [500, 110, 130])
        self.folders = make_tree(["Folder", "Size"], [500, 110])
        self.tabs = QTabWidget()
        self.tabs.addTab(self.files, "Files")
        self.tabs.addTab(self.folders, "Folders")
        self.box.addWidget(self.tabs, 1)
        show = QPushButton("Show in Explorer")
        show.clicked.connect(self.show_current)
        bottom = QHBoxLayout()
        bottom.addWidget(show)
        bottom.addStretch(1)
        self.box.addLayout(bottom)
        for tree in (self.files, self.folders):
            tree.itemDoubleClicked.connect(lambda *_: self.show_current())

    def toggle(self):
        if self.busy:
            self.cancel()
            self.status.setText("Stopping…")
            return
        root = self.drives.currentText()
        if self.start(lambda progress, stop: largefiles.scan(root, progress, stop), self.fill, self.failed, self.status.setText):
            self.scan_button.setText("Stop")
            self.status.setText("Reading the drive…")

    def failed(self, message):
        self.scan_button.setText("Scan drive")
        self.status.setText(message)

    def fill(self, report):
        for tree, rows in ((self.files, report.files), (self.folders, report.folders)):
            tree.setSortingEnabled(False)
            tree.clear()
            for size, path, *modified in rows:
                row = Row([path])
                size_cell(row, 1, size)
                row.setToolTip(0, path)
                if modified:
                    row.setText(2, age_text(modified[0]))
                    row.setData(2, SORT_ROLE, modified[0])
                tree.addTopLevelItem(row)
            tree.setSortingEnabled(True)
            tree.sortByColumn(1, Qt.DescendingOrder)
        self.scan_button.setText("Scan drive")
        note = f" {report.unreadable:,} places need administrator rights to read." if report.unreadable else ""
        self.status.setText(f"{'Stopped early. ' if self.worker.cancelled else ''}{report.file_count:,} files checked.{note}")

    def show_current(self):
        row = self.tabs.currentWidget().currentItem()
        if row and os.path.lexists(row.text(0)):
            winapi.show_in_explorer(row.text(0))


class HistoryPage(Page):
    def __init__(self):
        super().__init__("History", "Everything this app has cleaned, closed or switched, newest first.")
        self.tree = make_tree(["When", "Action", "What", "Result", "Freed", "Message"], [140, 160, 300, 70, 90, 220], stretch=2)
        self.box.addWidget(self.tree, 1)
        show = QPushButton("Show log file")
        show.clicked.connect(lambda: winapi.show_in_explorer(log_path() if os.path.exists(log_path()) else os.path.dirname(log_path())))
        bottom = QHBoxLayout()
        bottom.addWidget(show)
        bottom.addStretch(1)
        self.box.addLayout(bottom)

    def opened(self):
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        for e in read_log():
            when = datetime.fromisoformat(e["time"])
            row = Row([when.strftime("%Y-%m-%d %H:%M"), e["action"], e["target"], e["status"].capitalize(), "", e["message"]])
            row.setData(0, SORT_ROLE, when.timestamp())
            size_cell(row, 4, e["freed"])
            for column in (2, 5):
                row.setToolTip(column, row.text(column))
            self.tree.addTopLevelItem(row)
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(0, Qt.DescendingOrder)
