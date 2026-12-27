from __future__ import annotations

import traceback

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtWidgets import QLabel, QTreeWidgetItem, QVBoxLayout, QWidget

SORT_ROLE = Qt.UserRole + 1
DATA_ROLE = Qt.UserRole


class Worker(QThread):
    """Runs one job off the window's thread, so the window never freezes."""
    progress = Signal(str)
    result = Signal(object)
    error = Signal(str)

    def __init__(self, job, parent: QObject):
        super().__init__(parent)
        self.job, self.cancelled = job, False

    def run(self):
        try:
            self.result.emit(self.job(self.progress.emit, lambda: self.cancelled))
        except Exception as e:
            traceback.print_exc()
            self.error.emit(str(e) or type(e).__name__)


class Row(QTreeWidgetItem):
    """A row that sorts by the real number or date behind the text."""

    def __lt__(self, other):
        column = self.treeWidget().sortColumn() if self.treeWidget() else 0
        a, b = self.data(column, SORT_ROLE), other.data(column, SORT_ROLE)
        if a is not None and b is not None:
            return a < b
        return self.text(column).lower() < other.text(column).lower()


class Page(QWidget):
    def __init__(self, title: str, intro: str):
        super().__init__()
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(28, 16, 28, 20)
        self.box.setSpacing(10)
        heading = QLabel(title)
        heading.setObjectName("title")
        text = QLabel(intro)
        text.setWordWrap(True)
        text.setObjectName("muted")
        self.box.addWidget(heading)
        self.box.addWidget(text)
        self.worker: Worker | None = None

    def start(self, job, done, failed, progress=None) -> bool:
        if self.worker and self.worker.isRunning():
            return False
        self.worker = Worker(job, self)
        self.worker.result.connect(done)
        self.worker.error.connect(failed)
        if progress:
            self.worker.progress.connect(progress)
        self.worker.start()
        return True

    def cancel(self):
        if self.worker:
            self.worker.cancelled = True

    @property
    def busy(self) -> bool:
        return bool(self.worker and self.worker.isRunning())

    def opened(self):
        """Called each time the page is shown."""
