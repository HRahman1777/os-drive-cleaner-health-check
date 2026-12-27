"""The page used for both junk files and app leftovers: scan, tick, preview, clean."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QHBoxLayout, QHeaderView, QLabel, QMessageBox, QProgressBar, QPushButton, QSplitter,
                               QTextBrowser, QTreeWidget)

from .. import winapi
from ..cleaning import clean
from ..core import ADMIN, EMPTY_BIN, GUESS, RECYCLE, Item, Locations, Result, age_text, human
from .common import DATA_ROLE, SORT_ROLE, Page, Row

NAME, SIZE, CHANGED, ADVICE = range(4)


class CleanPage(Page):
    cleaned = Signal()

    def __init__(self, title: str, intro: str, groups: list[str], scanner, loc: Locations, offer_recommended: bool):
        super().__init__(title, intro)
        self.groups, self.scanner, self.loc = groups, scanner, loc
        self.items: list[Item] = []

        self.scan_button = QPushButton("Scan")
        self.scan_button.setObjectName("primary")
        self.scan_button.clicked.connect(self.toggle_scan)
        self.pick_button = QPushButton("Tick everything marked safe")
        self.pick_button.clicked.connect(lambda: self.tick(lambda i: i.recommended))
        self.pick_button.setVisible(offer_recommended)
        self.none_button = QPushButton("Untick all")
        self.none_button.clicked.connect(lambda: self.tick(lambda i: False))
        self.status = QLabel("Scanning only reads. Nothing changes until you tick items and confirm.")
        self.status.setObjectName("muted")
        top = QHBoxLayout()
        for w in (self.scan_button, self.pick_button, self.none_button):
            top.addWidget(w)
        top.addWidget(self.status, 1)
        self.box.addLayout(top)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(4)
        self.bar.hide()
        self.box.addWidget(self.bar)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Item", "Size", "Last changed", "Advice"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setAllColumnsShowFocus(True)
        self.tree.setSortingEnabled(True)
        self.tree.header().setSectionResizeMode(NAME, QHeaderView.Stretch)
        self.tree.header().setStretchLastSection(False)
        for column, width in ((SIZE, 110), (CHANGED, 130), (ADVICE, 120)):
            self.tree.setColumnWidth(column, width)
        self.tree.itemChanged.connect(self.update_total)
        self.tree.currentItemChanged.connect(self.show_details)
        self.details = QTextBrowser()
        self.details.setOpenLinks(False)
        self.details.setPlaceholderText("Select a row to see what it is and what is inside.")
        self.open_button = QPushButton("Show in Explorer")
        self.open_button.setEnabled(False)
        self.open_button.clicked.connect(self.open_current)
        split = QSplitter(Qt.Vertical)
        split.addWidget(self.tree)
        split.addWidget(self.details)
        split.setSizes([430, 150])
        split.setCollapsible(0, False)
        self.box.addWidget(split, 1)

        self.total = QLabel("Nothing ticked")
        self.total.setObjectName("total")
        self.clean_button = QPushButton("Clean ticked items…")
        self.clean_button.setObjectName("danger")
        self.clean_button.setEnabled(False)
        self.clean_button.clicked.connect(self.confirm)
        bottom = QHBoxLayout()
        bottom.addWidget(self.open_button)
        bottom.addStretch(1)
        bottom.addWidget(self.total)
        bottom.addWidget(self.clean_button)
        self.box.addLayout(bottom)

    # ------------------------------------------------------------- scanning

    def set_working(self, working: bool, text: str = ""):
        self.bar.setVisible(working)
        self.tree.setEnabled(not working)
        for b in (self.pick_button, self.none_button):
            b.setEnabled(not working)
        self.scan_button.setText("Stop" if working else "Scan again")
        self.scan_button.setEnabled(True)
        self.status.setText(text)
        self.update_total()

    def toggle_scan(self):
        if self.busy:
            self.cancel()
            self.scan_button.setEnabled(False)
            self.status.setText("Stopping…")
            return
        self.scan()

    def scan(self):
        if self.start(lambda progress, stop: self.scanner(self.loc, progress, stop), self.scanned, self.failed,
                      lambda text: self.status.setText(f"Checking: {text}")):
            self.set_working(True, "Scanning…")

    def failed(self, message: str):
        self.set_working(False, "It stopped because of an error.")
        QMessageBox.warning(self, "Something went wrong", message)

    def scanned(self, items: list[Item]):
        stopped = self.worker.cancelled
        self.fill(items)
        found = human(sum(i.size or 0 for i in items))
        self.set_working(False, f"{'Stopped early. ' if stopped else ''}Found {len(items):,} items, {found}.")

    def fill(self, items: list[Item]):
        self.items = items
        self.tree.blockSignals(True)
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        self.details.clear()
        self.open_button.setEnabled(False)
        for group in self.groups:
            members = [i for i in items if i.group == group]
            if not members:
                continue
            size = sum(i.size or 0 for i in members)
            parent = Row([f"{group} ({len(members):,})", human(size), "", ""])
            parent.setData(SIZE, SORT_ROLE, float(size))
            parent.setFlags(parent.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsAutoTristate)
            font = parent.font(NAME)
            font.setBold(True)
            parent.setFont(NAME, font)
            parent.setFont(SIZE, font)
            for item in members:
                text = human(item.size) if not item.partial else f"at least {human(item.size)}"
                row = Row([item.name, text, age_text(item.modified), item.advice])
                row.setData(NAME, DATA_ROLE, item)
                row.setData(SIZE, SORT_ROLE, float(-1 if item.size is None else item.size))
                row.setData(CHANGED, SORT_ROLE, float(item.modified))
                row.setTextAlignment(SIZE, Qt.AlignRight | Qt.AlignVCenter)
                row.setFlags(row.flags() | Qt.ItemIsUserCheckable)
                row.setCheckState(NAME, Qt.Unchecked)
                row.setToolTip(NAME, item.path or item.name)
                parent.addChild(row)
            parent.setTextAlignment(SIZE, Qt.AlignRight | Qt.AlignVCenter)
            self.tree.addTopLevelItem(parent)
            parent.setExpanded(len(members) <= 60)
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(SIZE, Qt.DescendingOrder)
        self.tree.blockSignals(False)
        self.update_total()

    # ------------------------------------------------------------ selecting

    def rows(self):
        for i in range(self.tree.topLevelItemCount()):
            parent = self.tree.topLevelItem(i)
            for j in range(parent.childCount()):
                yield parent.child(j)

    def tick(self, wanted):
        self.tree.blockSignals(True)
        for row in self.rows():
            row.setCheckState(NAME, Qt.Checked if wanted(row.data(NAME, DATA_ROLE)) else Qt.Unchecked)
        self.tree.blockSignals(False)
        self.tree.viewport().update()
        self.update_total()

    def ticked(self) -> list[Item]:
        return [r.data(NAME, DATA_ROLE) for r in self.rows() if r.checkState(NAME) == Qt.Checked]

    def update_total(self, *_):
        chosen = self.ticked()
        size = human(sum(i.size or 0 for i in chosen))
        unknown = " plus some of unknown size" if any(i.size is None for i in chosen) else ""
        self.total.setText(f"{len(chosen):,} ticked, {size}{unknown}" if chosen else "Nothing ticked")
        self.clean_button.setEnabled(bool(chosen) and not self.bar.isVisibleTo(self))

    def show_details(self, row, _=None):
        item = row.data(NAME, DATA_ROLE) if row else None
        self.open_button.setEnabled(bool(item and item.path and os.path.lexists(item.path)))
        if not item:
            self.details.clear()
            return
        lines = [item.name, item.note, ""]
        if item.action == RECYCLE:
            lines[2] = "It moves to the Recycle Bin, so you can restore it."
        else:
            lines[2] = "It is deleted for good and can't be undone." + (" Windows will ask for administrator rights." if item.action == ADMIN else "")
        if item.close_first:
            lines.append(f"Close {', '.join(item.close_first)} first.")
        if item.path:
            lines += ["", item.path]
            if os.path.isdir(item.path):
                try:
                    names = sorted((not e.is_dir(), e.name.lower(), e.name + ("\\" if e.is_dir() else "")) for e in os.scandir(item.path))
                    lines += [f"    {n}" for _, _, n in names[:100]]
                    if len(names) > 100:
                        lines.append(f"    and {len(names) - 100:,} more")
                    if not names:
                        lines.append("    (empty)")
                except OSError:
                    lines.append("    Windows only shows the contents to administrators.")
        self.details.setPlainText("\n".join(lines))

    def open_current(self):
        row = self.tree.currentItem()
        item = row.data(NAME, DATA_ROLE) if row else None
        if item and item.path:
            winapi.show_in_explorer(item.path)

    # -------------------------------------------------------------- cleaning

    def confirm(self):
        chosen = self.ticked()
        if not chosen or self.busy:
            return
        undoable = [i for i in chosen if i.undoable]
        forever = [i for i in chosen if not i.undoable]
        parts = []
        if forever:
            parts.append(f"<b>{len(forever):,} item(s), {human(sum(i.size or 0 for i in forever))}, will be deleted for good.</b> This can't be undone.")
        careful = [i for i in forever if not i.recommended]
        if careful:
            names = "".join(f"<li>{_escape(i.name)}</li>" for i in careful[:8])
            more = f"<li>and {len(careful) - 8:,} more</li>" if len(careful) > 8 else ""
            parts.append(f"These are marked “Check first”:<ul>{names}{more}</ul>")
        if undoable:
            parts.append(f"<b>{len(undoable):,} item(s), {human(sum(i.size or 0 for i in undoable))}, will move to the Recycle Bin.</b> "
                         "The space comes back when you empty the bin.")
        if any(i.advice == GUESS for i in chosen):
            parts.append("App leftovers are guesses. An app that still needs one may lose its settings until you restore it.")
        if any(i.action == EMPTY_BIN for i in chosen):
            parts.append("Your Recycle Bin is emptied first.")
        if any(i.action == ADMIN for i in chosen) and not winapi.is_admin():
            parts.append("Windows will ask for administrator rights for some of these.")
        box = QMessageBox(QMessageBox.Warning, "Clean ticked items?", "<br><br>".join(parts), parent=self)
        box.setTextFormat(Qt.RichText)
        box.setDetailedText("\n".join(f"{human(i.size):>10}  {i.path or i.name}" for i in chosen))
        go = box.addButton("Clean now", QMessageBox.DestructiveRole)
        box.setDefaultButton(box.addButton(QMessageBox.Cancel))
        box.exec()
        if box.clickedButton() is go:
            self.run_clean(chosen)

    def run_clean(self, chosen: list[Item]):
        if self.start(lambda progress, stop: clean(chosen, self.loc, progress, stop), self.finished, self.failed,
                      lambda text: self.status.setText(f"Cleaning: {text}")):
            self.set_working(True, "Cleaning…")

    def finished(self, results: list[Result]):
        gone = {id(r.item) for r in results if r.status == "done"}
        self.fill([i for i in self.items if id(i) not in gone])
        freed = human(sum(r.freed for r in results))
        moved = [r for r in results if r.status == "done" and r.item.undoable]
        rest = [r for r in results if r.status != "done"]
        text = f"Freed {freed}."
        if moved:
            text += f" Moved {len(moved):,} to the Recycle Bin."
        if rest:
            text += f" {len(rest):,} not fully cleaned."
        self.set_working(False, text)
        self.cleaned.emit()
        box = QMessageBox(QMessageBox.Information, "Cleaning finished", text, parent=self)
        if rest:
            box.setInformativeText("\n".join(f"{r.item.name}: {r.message}" for r in rest[:6])
                                   + ("\nThe History page has the full list." if len(rest) > 6 else ""))
        box.exec()


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
