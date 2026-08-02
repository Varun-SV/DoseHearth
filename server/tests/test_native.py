from __future__ import annotations

import json
from pathlib import Path

from dosehearth.native import doctor, parse_args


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
