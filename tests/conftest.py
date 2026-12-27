import os
import time

import pytest

from cleaner.core import Locations


def make(path, size=100, age_days=5):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    old = time.time() - age_days * 86400
    os.utime(path, (old, old))
    return path


@pytest.fixture
def loc(tmp_path, monkeypatch):
    """A dummy Windows drive. No test touches the real app data folders."""
    monkeypatch.setenv("JHOKJHOKE_DATA_DIR", str(tmp_path / "log"))
    names = {"local": "Local", "roaming": "Roaming", "locallow": "LocalLow", "programdata": "ProgramData", "windows": "Windows"}
    for n in names.values():
        (tmp_path / "pc" / n).mkdir(parents=True)
    (tmp_path / "pc" / "Local" / "Temp").mkdir()
    return Locations(**{k: str(tmp_path / "pc" / v) for k, v in names.items()}, drive="C:\\", app_temp="")
