"""Regression coverage for live native network status snapshots."""

from __future__ import annotations

import json
from pathlib import Path

import dosehearth.runtime_state as runtime_state
from dosehearth.routers.system import _network_status


def test_runtime_state_includes_advertised_url_for_server_lifetime() -> None:
    assert runtime_state.current_runtime_endpoint() is None
    assert runtime_state.current_runtime_tls_enabled() is None
    assert runtime_state.current_runtime_advertised_url() is None

    with runtime_state.active_runtime_network(
        ("127.0.0.1", 8765),
        tls_enabled=False,
        advertised_url="https://active.example",
    ):
        assert runtime_state.current_runtime_endpoint() == ("127.0.0.1", 8765)
        assert runtime_state.current_runtime_tls_enabled() is False
        assert runtime_state.current_runtime_advertised_url() == "https://active.example"

    assert runtime_state.current_runtime_endpoint() is None
    assert runtime_state.current_runtime_tls_enabled() is None
    assert runtime_state.current_runtime_advertised_url() is None


def test_status_uses_startup_advertised_url_until_restart(
    tmp_path: Path, monkeypatch
) -> None:
    (tmp_path / "network.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "listen_mode": "local",
                "port": 8765,
                "advertised_url": "https://pending.example",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("DOSEHEARTH_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(runtime_state, "_runtime_endpoint", ("127.0.0.1", 8765))
    monkeypatch.setattr(runtime_state, "_runtime_tls_enabled", False)
    monkeypatch.setattr(runtime_state, "_runtime_advertised_url", "https://active.example")

    network = _network_status()

    assert network.advertised_url == "https://active.example"
    assert network.browser_url == "https://active.example"
