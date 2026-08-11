from __future__ import annotations

import importlib.util
import subprocess
import unittest
from pathlib import Path
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "release" / "smoke_native_runtime.py"
SPEC = importlib.util.spec_from_file_location("smoke_native_runtime", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
smoke = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(smoke)


class StopServerTests(unittest.TestCase):
    def test_windows_stops_the_entire_pyinstaller_process_tree(self) -> None:
        server = mock.Mock()
        server.pid = 4242
        server.poll.return_value = None
        server.stdout = mock.Mock()

        taskkill = mock.Mock(returncode=0)
        with mock.patch.object(smoke.os, "name", "nt"), mock.patch.object(
            smoke.subprocess, "run", return_value=taskkill
        ) as run:
            smoke.stop_server(server)

        run.assert_called_once_with(
            ["taskkill", "/PID", "4242", "/T", "/F"],
            check=False,
            capture_output=True,
            text=True,
        )
        server.terminate.assert_not_called()
        server.wait.assert_called_once_with(timeout=10)
        server.stdout.close.assert_called_once_with()

    def test_posix_terminates_and_waits_for_server(self) -> None:
        server = mock.Mock()
        server.poll.return_value = None
        server.stdout = None

        with mock.patch.object(smoke.os, "name", "posix"), mock.patch.object(
            smoke.subprocess, "run"
        ) as run:
            smoke.stop_server(server)

        run.assert_not_called()
        server.terminate.assert_called_once_with()
        server.wait.assert_called_once_with(timeout=10)

    def test_timeout_escalates_to_kill(self) -> None:
        server = mock.Mock()
        server.poll.return_value = None
        server.stdout = None
        server.wait.side_effect = [subprocess.TimeoutExpired("server", 10), 0]

        with mock.patch.object(smoke.os, "name", "posix"):
            smoke.stop_server(server)

        server.terminate.assert_called_once_with()
        server.kill.assert_called_once_with()
        self.assertEqual(
            server.wait.call_args_list,
            [mock.call(timeout=10), mock.call(timeout=5)],
        )


if __name__ == "__main__":
    unittest.main()
