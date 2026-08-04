from __future__ import annotations

import json
import os
from pathlib import Path

from dosehearth.native import doctor, parse_args, serve


def test_doctor_initializes_private_runtime_layout(tmp_path: Path) -> None:
    result = doctor(tmp_path)
    assert result["status"] == "ok"
    assert (tmp_path / "backups").is_dir()
    assert (tmp_path / "documents").is_dir()
    marker = json.loads((tmp_path / "runtime.json").read_text(encoding="utf-8"))
    assert marker["medical_capability"] == "administrative_only"


def test_native_cli_defaults_to_loopback() -> None:
    args = parse_args([])
    assert args.command == "serve"
    assert args.host == "127.0.0.1"
    assert args.port == 8765


def test_serve_points_the_database_at_the_installed_data_directory(
    tmp_path: Path, monkeypatch
) -> None:
    """dosehearth.db resolves the embedded SQLite path from DOSEHEARTH_STATE_DIR.

    If serve() does not set it, the native package writes the household's
    records into the invoking user's home directory instead of the data
    directory the installer created and the uninstaller preserves.
    """

    monkeypatch.delenv("DOSEHEARTH_STATE_DIR", raising=False)
    recorded: dict[str, object] = {}

    def fake_run(app: str, **kwargs: object) -> None:
        recorded["app"] = app

    monkeypatch.setattr("uvicorn.run", fake_run)
    serve("127.0.0.1", 8765, tmp_path)

    assert recorded["app"] == "dosehearth.api:app"
    assert os.environ["DOSEHEARTH_STATE_DIR"] == str(tmp_path)
