"""Small cross-platform tray controller for desktop server installations."""

from __future__ import annotations

import os
import platform
import subprocess
import urllib.error
import urllib.request
import webbrowser
from collections.abc import Callable
from pathlib import Path

SERVICE_NAME = "DoseHearth"
LAUNCHD_LABEL = "in.varunsv.dosehearth.server"


def _healthy(url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{url.rstrip('/')}/healthz", timeout=2) as response:
            return response.status == 200
    except (OSError, urllib.error.URLError):
        return False


def _service_command(action: str) -> list[str] | None:
    system = platform.system()
    if system == "Windows":
        verb = {"start": "start", "stop": "stop"}.get(action)
        if verb:
            return ["sc.exe", verb, SERVICE_NAME]
        if action == "restart":
            return ["powershell.exe", "-NoProfile", "-Command", f"Restart-Service {SERVICE_NAME}"]
    elif system == "Darwin":
        if action == "restart":
            return ["launchctl", "kickstart", "-k", f"system/{LAUNCHD_LABEL}"]
        if action == "start":
            return ["launchctl", "kickstart", f"system/{LAUNCHD_LABEL}"]
        if action == "stop":
            return ["launchctl", "kill", "SIGTERM", f"system/{LAUNCHD_LABEL}"]
    else:
        return ["systemctl", action, "dosehearth.service"]
    return None


def _control(action: str) -> None:
    command = _service_command(action)
    if command is not None:
        subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _open_path(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        os.startfile(path)  # type: ignore[attr-defined]
    elif platform.system() == "Darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def run_tray(url: str, data_dir: Path) -> None:
    try:
        import pystray
        from PIL import Image, ImageDraw
    except ImportError as error:
        raise RuntimeError(
            "the tray controller requires the native desktop dependencies"
        ) from error

    image = Image.new("RGBA", (64, 64), "#fffaf2")
    draw = ImageDraw.Draw(image)
    draw.polygon(((8, 29), (32, 8), (56, 29), (56, 56), (8, 56)), fill="#51305b")
    draw.ellipse((19, 24, 37, 43), fill="#e77b62")
    draw.ellipse((28, 24, 46, 43), fill="#e77b62")
    draw.polygon(((19, 33), (46, 33), (32, 51)), fill="#e77b62")

    icon: pystray.Icon

    def open_admin(_: object = None, __: object = None) -> None:
        webbrowser.open(url)

    def open_logs(_: object = None, __: object = None) -> None:
        _open_path(data_dir / "logs")

    def action(name: str) -> Callable[[object, object], None]:
        def callback(_: object = None, __: object = None) -> None:
            _control(name)

        return callback

    def status_text(_: object) -> str:
        return "Server online" if _healthy(url) else "Server unavailable"

    def quit_tray(_: object = None, __: object = None) -> None:
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem(status_text, None, enabled=False),
        pystray.MenuItem("Open DoseHearth", open_admin, default=True),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Restart server", action("restart")),
        pystray.MenuItem("Start server", action("start")),
        pystray.MenuItem("Stop server", action("stop")),
        pystray.MenuItem("Open logs", open_logs),
        pystray.MenuItem("Check for updates", lambda *_: webbrowser.open(
            "https://github.com/Varun-SV/DoseHearth/releases/latest"
        )),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit tray", quit_tray),
    )
    icon = pystray.Icon("DoseHearth", image, "DoseHearth Server", menu)
    icon.run()
