"""Run the built UI and native service on loopback with a separate synthetic household."""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import time
from contextlib import contextmanager, suppress
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1"


@contextmanager
def local_model_server(models: Path | None):
    if models is None:
        yield
        return
    ollama = shutil.which("ollama")
    if not ollama or not (models / "manifests").is_dir():
        raise SystemExit("Install Ollama and select an existing Ollama models directory.")
    port = 11434
    with socket.socket() as check:
        try:
            check.bind((HOST, port))
        except OSError as exc:
            raise SystemExit(
                "Port 11434 is busy. Omit --ollama-models to use an existing provider."
            ) from exc

    env = dict(
        os.environ,
        OLLAMA_HOST=f"{HOST}:{port}",
        OLLAMA_MODELS=str(models.resolve()),
        OLLAMA_NO_CLOUD="1",
        OLLAMA_NUM_PARALLEL="1",
        OLLAMA_CONTEXT_LENGTH="4096",
    )
    process = subprocess.Popen([ollama, "serve"], env=env)
    try:
        for _ in range(100):
            if process.poll() is not None:
                raise SystemExit("Ollama exited before accepting connections.")
            try:
                with socket.create_connection((HOST, port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.2)
        else:
            raise SystemExit("Timed out waiting for the local model server.")
        print("In Records, choose Configure models and then Ollama on this server.", flush=True)
        yield
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--ollama-models", type=Path, help="Start Ollama with this local model store"
    )
    args = parser.parse_args()
    web = ROOT / "web" / "dist"
    if not (web / "index.html").is_file():
        parser.error("Build the web client first with npm run build in web/.")
    if not 1 <= args.port <= 65535 or (args.ollama_models and args.port == 11434):
        parser.error("Choose a valid port separate from the model server.")

    # A developer shell can point at a real database, key or storage directory.
    # Clear overrides in this process before importing any application modules.
    for key in list(os.environ):
        if key.startswith("DOSEHEARTH_"):
            del os.environ[key]
    os.environ["DOSEHEARTH_WEB_ROOT"] = str(web)
    os.environ["DOSEHEARTH_PHONE_ACCESS_DEFAULT"] = "false"
    state = ROOT / "data" / "evaluation"
    from dosehearth.native import serve

    with local_model_server(args.ollama_models):
        print(f"Synthetic data only. Evaluation state persists in {state}", flush=True)
        print(f"Open http://{HOST}:{args.port} after startup. Press Ctrl+C to stop.", flush=True)
        serve(state, host_override=HOST, port_override=args.port)


if __name__ == "__main__":
    with suppress(KeyboardInterrupt):
        main()
