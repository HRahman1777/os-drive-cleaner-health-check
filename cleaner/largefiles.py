"""Finds the biggest files and folders on a drive. Only reads, and offers no delete."""
from __future__ import annotations

import heapq
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from queue import SimpleQueue

from .core import ONLINE_ONLY


@dataclass
class DriveReport:
    files: list[tuple[int, str, float]] = field(default_factory=list)    # size, path, modified
    folders: list[tuple[int, str]] = field(default_factory=list)
    file_count: int = 0
    unreadable: int = 0


def _read_folder(folder: str):
    own = count = errors = 0
    subfolders, files = [], []
    try:
        with os.scandir(folder) as it:
            for e in it:
                try:
                    if e.is_dir(follow_symlinks=False):
                        if not e.is_junction():
                            subfolders.append(e.path)
                    elif not e.is_symlink():
                        st = e.stat(follow_symlinks=False)
                        if not st.st_file_attributes & ONLINE_ONLY:
                            own += st.st_size
                            count += 1
                            if st.st_size > 1 << 20:
                                files.append((st.st_size, e.path, st.st_mtime))
                except OSError:
                    errors += 1
    except OSError:
        errors += 1
    return folder, own, count, errors, subfolders, files


def scan(root: str, progress=lambda text: None, stop=lambda: False, top: int = 200) -> DriveReport:
    report, heap, sizes, shown = DriveReport(), [], {}, 0
    # Most of the time is spent waiting for Windows and the antivirus, so several folders are read at once.
    answers: SimpleQueue = SimpleQueue()
    with ThreadPoolExecutor(12) as pool:
        def read(folder):
            pool.submit(lambda: answers.put(_read_folder(folder)))

        read(root)
        waiting = 1
        while waiting:
            if stop():
                pool.shutdown(cancel_futures=True)
                break
            folder, own, count, errors, subfolders, files = answers.get()
            waiting += len(subfolders) - 1
            sizes[folder] = own
            report.file_count += count
            report.unreadable += errors
            for sub in subfolders:
                read(sub)
            if files:
                heap = heapq.nlargest(top, heap + files)
            if report.file_count - shown >= 5000:
                shown = report.file_count
                progress(f"{shown:,} files checked")
    report.files = heap

    # Add each folder's size to its parent, deepest first.
    biggest_child: dict[str, int] = {}
    for folder in sorted(sizes, key=lambda p: p.count("\\") + (p != root), reverse=True):
        parent = os.path.dirname(folder)
        if folder != root and parent in sizes:
            sizes[parent] += sizes[folder]
            biggest_child[parent] = max(biggest_child.get(parent, 0), sizes[folder])
    # Leave out folders that are only a wrapper around one big subfolder.
    useful = ((s, p) for p, s in sizes.items() if p != root and biggest_child.get(p, 0) < s * 0.9)
    report.folders = heapq.nlargest(top, useful)
    return report
