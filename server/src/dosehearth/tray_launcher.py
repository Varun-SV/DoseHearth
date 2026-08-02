"""Windowed entry point used by packaged desktop tray controllers."""

from __future__ import annotations

import os
import platform
from pathlib import Path

from dosehearth.tray import run_tray


def data_dir() -> Path:
    override = os.getenv("DOSEHEARTH_DATA_DIR")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        return Path(os.getenv("PROGRAMDATA", "C:/ProgramData")) / "DoseHearth"
    if platform.system() == "Darwin":
        return Path("/Library/Application Support/DoseHearth/data")
    return Path("/var/lib/dosehearth")

if __name__ == "__main__":
    run_tray(
        os.getenv("DOSEHEARTH_ADMIN_URL", "http://127.0.0.1:8765"),
        data_dir(),
    )
