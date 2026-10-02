"""Populated 0.1.5 schema upgrade with the Windows timezone boundary."""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4, uuid5
from zoneinfo import TZPATH, ZoneInfo, reset_tzpath

from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import MetaData, create_engine, text

from dosehearth import api, db, migrate, native
from dosehearth.domain.scheduling import OCCURRENCE_NAMESPACE
from dosehearth.security import hash_password

PASSWORD = "disposable-upgrade-probe-password"


def seed_015(data_dir: Path) -> None:
    """Seed the schema shipped by tag v0.1.5, also used by Windows CI."""
    native.initialize_layout(data_dir)
    url = f"sqlite+pysqlite:///{data_dir / 'dosehearth.sqlite3'}"
    command.upgrade(migrate.alembic_config(url), "c7f5a1e8d920")
    engine = create_engine(url)
    tables = MetaData()
    tables.reflect(engine)
    ids = {
        name: uuid4().hex for name in ("household", "account", "profile", "medication", "regimen")
    }
    now = datetime(2026, 8, 1, tzinfo=UTC)
    with engine.begin() as connection:
        connection.execute(
            tables.tables["households"]
            .insert()
            .values(
                id=ids["household"],
                name="0.1.5 upgrade probe",
                default_locale="en-IN",
                default_timezone="Asia/Kolkata",
                push_relay_enabled=False,
                created_at=now,
            )
        )
        connection.execute(
            tables.tables["accounts"]
            .insert()
            .values(
                id=ids["account"],
                login_name="upgrade-probe",
                password_hash=hash_password(PASSWORD),
                display_name="Upgrade manager",
                password_reset_required=False,
                created_at=now,
            )
        )
        connection.execute(
            tables.tables["memberships"]
            .insert()
            .values(
                id=uuid4().hex,
                household_id=ids["household"],
                account_id=ids["account"],
                role="manager",
                created_at=now,
            )
        )
        connection.execute(
            tables.tables["profiles"]
            .insert()
            .values(
                id=ids["profile"],
                household_id=ids["household"],
                profile_type="adult",
                display_name="Retained profile",
                timezone="Asia/Kolkata",
                created_at=now,
            )
        )
        connection.execute(
            tables.tables["medications"]
            .insert()
            .values(
                id=ids["medication"],
                household_id=ids["household"],
                exact_wording="Upgrade probe tablet",
                canonical_unit="tablet",
                unit_conversions=[],
                created_at=now,
            )
        )
        connection.execute(
            tables.tables["regimens"]
            .insert()
            .values(
                id=ids["regimen"],
                household_id=ids["household"],
                profile_id=ids["profile"],
                medication_id=ids["medication"],
                status="active",
                schedule_rule={"kind": "fixed", "local_times": ["08:00", "20:00"]},
                home_timezone="Asia/Kolkata",
                timezone_behavior="home",
                dose_quantity="1",
                dose_unit="tablet",
                start_at=now,
                created_at=now,
            )
        )
        connection.execute(
            tables.tables["stock_lots"]
            .insert()
            .values(
                id=uuid4().hex,
                household_id=ids["household"],
                medication_id=ids["medication"],
                canonical_unit="tablet",
                quantity="20",
                created_at=now,
            )
        )
        regimen_id = UUID(ids["regimen"])
        occurred = datetime(2026, 8, 2, 2, 30, tzinfo=UTC)
        legacy_id = uuid5(
            OCCURRENCE_NAMESPACE,
            f"{regimen_id}:{regimen_id}:fixed:2026-08-02T08:00:00:"
            f"Asia/Kolkata:{occurred.isoformat()}:default",
        )
        connection.execute(
            tables.tables["dose_events"]
            .insert()
            .values(
                id=uuid4().hex,
                household_id=ids["household"],
                profile_id=ids["profile"],
                regimen_id=ids["regimen"],
                occurrence_id=legacy_id.hex,
                action="skipped",
                occurred_at=occurred,
                recorded_at=occurred,
                recorded_by=ids["account"],
                device_id=uuid4().hex,
                device_sequence=1,
            )
        )
    engine.dispose()


def test_populated_015_native_upgrade_preserves_household_and_schedule(tmp_path, monkeypatch):
    seed_015(tmp_path)
    monkeypatch.setenv("DOSEHEARTH_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("DOSEHEARTH_NATIVE_RUNTIME", "true")
    monkeypatch.setenv("DOSEHEARTH_REMINDER_WORKER", "false")
    monkeypatch.delenv("DOSEHEARTH_BACKUP_PASSPHRASE", raising=False)
    engine = db.create_db_engine(f"sqlite+pysqlite:///{tmp_path / 'dosehearth.sqlite3'}")
    db.configure(engine)
    reset_tzpath(())
    ZoneInfo.clear_cache()
    try:
        with TestClient(api.app) as client:
            assert client.get("/healthz").json()["status"] == "ok"
            assert client.get("/api/v1/setup/status").json()["configured"] is True
            response = client.post(
                "/api/v1/auth/login", json={"login_name": "upgrade-probe", "password": PASSWORD}
            )
            assert response.status_code == 200, response.text
            headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
            for path in (
                "profiles",
                "medications",
                "schedule/today",
                "inventory/lots",
                "routines/anchors",
                "doses/attention",
                "reminders/inbox",
            ):
                response = client.get(f"/api/v1/{path}", headers=headers)
                assert response.status_code == 200, (path, response.text)
            schedule = client.get(
                "/api/v1/schedule",
                headers=headers,
                params={
                    "window_start": "2026-08-02T00:00:00Z",
                    "window_end": "2026-08-03T00:00:00Z",
                },
            )
            assert schedule.status_code == 200, schedule.text
            assert [item["scheduled_at"] for item in schedule.json()] == [
                "2026-08-02T02:30:00Z",
                "2026-08-02T14:30:00Z",
            ]
            assert schedule.json()[0]["recorded_action"] == "skipped"
        assert migrate.current_revision(engine) == migrate.head_revision()
        with engine.connect() as connection:
            assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
            assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []
            assert connection.execute(text("select quantity from stock_lots")).scalar_one() == "20"
            assert (
                connection.execute(text("select default_timezone from households")).scalar_one()
                == "Asia/Kolkata"
            )
        assert len(list((tmp_path / "backups/pre-upgrade").glob("*.dhbackup"))) == 1
    finally:
        engine.dispose()
        reset_tzpath(TZPATH)
        ZoneInfo.clear_cache()


def test_native_migration_failure_restores_foreign_key_enforcement(tmp_path, monkeypatch):
    import pytest

    seed_015(tmp_path)
    engine = db.create_db_engine(f"sqlite+pysqlite:///{tmp_path / 'dosehearth.sqlite3'}")

    def fail_upgrade(**kwargs):
        raise RuntimeError("simulated failed migration")

    monkeypatch.setattr(migrate, "upgrade_to_head", fail_upgrade)
    try:
        with pytest.raises(RuntimeError, match="simulated failed migration"):
            migrate.ensure_current(engine)
        with engine.connect() as connection:
            assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
            assert connection.execute(text("SELECT count(*) FROM profiles")).scalar_one() == 1
    finally:
        engine.dispose()


def test_native_damaged_upgrade_refuses_to_offer_a_second_household(tmp_path, monkeypatch):
    import pytest

    seed_015(tmp_path)
    engine = db.create_db_engine(f"sqlite+pysqlite:///{tmp_path / 'dosehearth.sqlite3'}")
    migrate.ensure_current(engine)
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM tenant_directory"))
    db.configure(engine)
    monkeypatch.setenv("DOSEHEARTH_NATIVE_RUNTIME", "true")
    try:
        with (
            pytest.raises(RuntimeError, match="restore a verified pre-upgrade backup"),
            TestClient(api.app),
        ):
            pass
    finally:
        engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("data_dir", type=Path)
    seed_015(parser.parse_args().data_dir)
