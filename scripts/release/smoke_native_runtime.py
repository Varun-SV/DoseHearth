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
from pathlib import Path


def available_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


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
            check=True,
            capture_output=True,
            text=True,
        )
        diagnosis = json.loads(doctor.stdout)
        if diagnosis.get("status") != "ok":
            raise RuntimeError(f"packaged doctor failed: {diagnosis}")

        port = available_port()
        environment = os.environ.copy()
        environment["DOSEHEARTH_ACCESS_LOG"] = "false"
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
                    if health.get("status") == "ok":
                        with urllib.request.urlopen(
                            f"http://127.0.0.1:{port}/", timeout=2
                        ) as response:
                            web_admin = response.read().decode("utf-8")
                        if "DoseHearth" not in web_admin:
                            raise RuntimeError("packaged web administration shell is missing")
                        print(f"native runtime healthy at {url}")
                        return 0
                except (OSError, urllib.error.URLError, json.JSONDecodeError):
                    time.sleep(0.5)
            raise TimeoutError("packaged server did not become healthy within 30 seconds")
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
