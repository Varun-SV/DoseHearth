#!/usr/bin/env python3
"""Exercise a packaged DoseHearth executable without installing it system-wide."""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path


class WebAssets(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.paths: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        path = values.get("src") if tag == "script" else values.get("href")
        if (
            (
                tag == "script"
                or (tag == "link" and values.get("rel") in {"stylesheet", "modulepreload"})
            )
            and path
            and path.startswith("/assets/")
        ):
            self.paths.append(path)


def verify_web_and_setup(base_url: str) -> None:
    with urllib.request.urlopen(base_url + "/", timeout=5) as response:
        web_admin = response.read().decode("utf-8")
        if response.headers.get("Cache-Control") != "no-cache":
            raise RuntimeError("packaged web shell must revalidate after upgrades")
    if "DoseHearth" not in web_admin:
        raise RuntimeError("packaged web administration shell is missing")
    assets = WebAssets()
    assets.feed(web_admin)
    if not assets.paths:
        raise RuntimeError("packaged web JavaScript/CSS assets are missing")
    for path in assets.paths:
        with urllib.request.urlopen(base_url + path, timeout=5) as response:
            if not response.read() or "text/html" in response.headers.get("Content-Type", ""):
                raise RuntimeError(f"packaged web asset is invalid: {path}")
    # Exercise the exact Windows setup boundary: with PYTHONTZPATH empty,
    # ZoneInfo can only find Asia/Kolkata in the frozen tzdata package.
    payload = {
        "household_name": "Native smoke household",
        "default_timezone": "Asia/Kolkata",
        "manager_login_name": "smoke-manager",
        "manager_display_name": "Smoke manager",
        "manager_password": "native-smoke-disposable-password",
    }
    request = urllib.request.Request(
        base_url + "/api/v1/setup",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        session = json.load(response)
    request = urllib.request.Request(
        base_url + "/api/v1/profiles",
        data=json.dumps(
            {"display_name": "DST probe", "profile_type": "adult", "timezone": "America/New_York"}
        ).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {session['access_token']}",
        },
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        if json.load(response).get("timezone") != "America/New_York":
            raise RuntimeError("packaged timezone setup did not preserve the selected zone")


def available_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def stop_server(server: subprocess.Popen[str]) -> None:
    """Stop the smoke-test server and all PyInstaller one-file descendants."""
    if server.poll() is not None:
        return

    if os.name == "nt":
        # PyInstaller's one-file bootloader runs the application in a child
        # process. Terminating only the bootloader can orphan that child, which
        # keeps the SQLite database open and makes TemporaryDirectory cleanup
        # fail with WinError 32. taskkill /T tears down the complete process
        # tree while the bootloader is still alive.
        result = subprocess.run(
            ["taskkill", "/PID", str(server.pid), "/T", "/F"],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0 and server.poll() is None:
            server.terminate()
    else:
        server.terminate()

    try:
        server.wait(timeout=10)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait(timeout=5)
    finally:
        if server.stdout is not None:
            server.stdout.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    args = parser.parse_args()
    executable = args.executable.resolve()
    if not executable.is_file():
        raise FileNotFoundError(executable)

    with tempfile.TemporaryDirectory(prefix="dosehearth-native-smoke-") as temporary:
        data_dir = Path(temporary) / "data"
        doctor = subprocess.run(
            [str(executable), "doctor", "--data-dir", str(data_dir)],
            capture_output=True,
            text=True,
            check=False,
        )
        if doctor.returncode != 0:
            raise RuntimeError(
                "packaged doctor exited with status "
                f"{doctor.returncode}\nstdout:\n{doctor.stdout}\nstderr:\n{doctor.stderr}"
            )
        diagnosis = json.loads(doctor.stdout)
        if diagnosis.get("status") != "ok":
            raise RuntimeError(f"packaged doctor failed: {diagnosis}")

        port = available_port()
        environment = os.environ.copy()
        environment["DOSEHEARTH_ACCESS_LOG"] = "false"
        environment["PYTHONTZPATH"] = ""
        server = subprocess.Popen(
            [
                str(executable),
                "serve",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--data-dir",
                str(data_dir),
            ],
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            url = f"http://127.0.0.1:{port}/healthz"
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if server.poll() is not None:
                    output = server.stdout.read() if server.stdout else ""
                    raise RuntimeError(f"packaged server exited early:\n{output}")
                try:
                    with urllib.request.urlopen(url, timeout=2) as response:
                        health = json.load(response)
                except (OSError, urllib.error.URLError, json.JSONDecodeError):
                    time.sleep(0.5)
                    continue
                if health.get("status") == "ok":
                    # Setup failures are final: do not retry a write and hide
                    # its original error behind a later "already configured".
                    verify_web_and_setup(f"http://127.0.0.1:{port}")
                    print(f"native runtime healthy at {url}")
                    return 0
            raise TimeoutError("packaged server did not become healthy within 30 seconds")
        finally:
            stop_server(server)


if __name__ == "__main__":
    raise SystemExit(main())
