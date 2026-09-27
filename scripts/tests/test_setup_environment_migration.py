from __future__ import annotations

import hashlib
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / "packaging/posix/dosehearth"

REQUIRED_SECRETS = {
    "DOSEHEARTH_POSTGRES_ADMIN_PASSWORD",
    "DOSEHEARTH_RUNTIME_DATABASE_PASSWORD",
    "DOSEHEARTH_MIGRATION_DATABASE_PASSWORD",
    "DOSEHEARTH_BACKUP_DATABASE_PASSWORD",
    "DOSEHEARTH_RESTORE_DATABASE_PASSWORD",
    "DOSEHEARTH_MASTER_KEY",
    "DOSEHEARTH_BACKUP_PASSPHRASE",
    "DOSEHEARTH_RELAY_MASTER_KEY",
    "DOSEHEARTH_RELAY_CLIENT_TOKENS",
}


def _dotenv(path: Path) -> dict[str, str]:
    return {
        key: value
        for line in path.read_text(encoding="utf-8").splitlines()
        if "=" in line
        for key, value in [line.split("=", 1)]
    }


class SetupEnvironmentMigrationTests(unittest.TestCase):
    def test_doctor_fills_new_secrets_without_rotating_existing_values(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "installation"
            fake_bin = root / "bin"
            (home / "deploy").mkdir(parents=True)
            fake_bin.mkdir()

            compose = home / "compose.yaml"
            compose.write_text("services: {}\n", encoding="utf-8")
            (home / "deploy/Caddyfile").write_text("{}\n", encoding="utf-8")
            digest = hashlib.sha256(compose.read_bytes()).hexdigest()
            (home / "SHA256SUMS").write_text(
                f"{digest}  compose.yaml\n",
                encoding="utf-8",
            )
            environment_path = home / ".env"
            marker = root / "must-not-run"
            environment_path.write_text(
                "DOSEHEARTH_ENV=production\n"
                "DOSEHEARTH_POSTGRES_PASSWORD=legacy-admin-secret\n"
                "DOSEHEARTH_RUNTIME_DATABASE_PASSWORD=keep-runtime-secret\n"
                f"OPERATOR_LITERAL=$(touch {marker})\n",
                encoding="utf-8",
            )
            docker = fake_bin / "docker"
            docker.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            docker.chmod(0o755)
            process_environment = {
                **os.environ,
                "DOSEHEARTH_HOME": str(home),
                "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
            }

            first_values: dict[str, str] | None = None
            for _ in range(2):
                completed = subprocess.run(
                    [str(LAUNCHER), "doctor"],
                    check=False,
                    capture_output=True,
                    text=True,
                    env=process_environment,
                )
                self.assertEqual(completed.returncode, 0, completed.stderr)
                values = _dotenv(environment_path)
                self.assertTrue(REQUIRED_SECRETS <= values.keys())
                self.assertTrue(all(values[name] for name in REQUIRED_SECRETS))
                self.assertEqual(
                    values["DOSEHEARTH_POSTGRES_ADMIN_PASSWORD"],
                    "legacy-admin-secret",
                )
                self.assertEqual(
                    values["DOSEHEARTH_RUNTIME_DATABASE_PASSWORD"],
                    "keep-runtime-secret",
                )
                self.assertEqual(values["OPERATOR_LITERAL"], f"$(touch {marker})")
                if first_values is None:
                    first_values = values
                else:
                    self.assertEqual(values, first_values)

            self.assertFalse(marker.exists())
            self.assertEqual(stat.S_IMODE(environment_path.stat().st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()
