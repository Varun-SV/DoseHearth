"""Shared fixtures.

Each test gets its own in-memory database. ``StaticPool`` keeps every
connection pointed at the same in-memory instance, which SQLite would otherwise
discard between connections.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from dosehearth import db

# Stable only inside this disposable test process. Production refuses to boot
# without an operator-owned key or protected key file.
os.environ.setdefault(
    "DOSEHEARTH_MASTER_KEY",
    "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=",
)
os.environ.setdefault("DOSEHEARTH_BACKUP_PASSPHRASE", "disposable-test-backup-key")

MANAGER_PASSWORD = "correct-horse-battery"


@pytest.fixture()
def manager_password() -> str:
    return MANAGER_PASSWORD


@pytest.fixture()
def client() -> Iterator[TestClient]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    db.configure(engine)
    # The schema comes from Alembic, the same way it does in production
    # (api.py's lifespan calls ensure_current() on startup, below) — not from
    # create_all(), which would skip the migration path this suite is meant
    # to exercise.

    from dosehearth.api import app

    with TestClient(app) as test_client:
        yield test_client

    engine.dispose()


@pytest.fixture()
def manager(client: TestClient) -> dict[str, str]:
    """Configure the household and return an authorization header."""

    response = client.post(
        "/api/v1/setup",
        json={
            "household_name": "Test Household",
            "default_timezone": "Asia/Kolkata",
            "manager_login_name": "manager",
            "manager_display_name": "Manager",
            "manager_password": MANAGER_PASSWORD,
        },
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture()
def household(client: TestClient, manager: dict[str, str]) -> dict[str, Any]:
    """A profile, a medication with packaging conversions, and stock."""

    profile = client.post(
        "/api/v1/profiles",
        headers=manager,
        json={"display_name": "Amma", "profile_type": "adult", "timezone": "Asia/Kolkata"},
    ).json()

    medication = client.post(
        "/api/v1/medications",
        headers=manager,
        json={
            "exact_wording": "Metformin 500mg tablet",
            "canonical_unit": "tablet",
            "dose_form": "tablet",
            "unit_conversions": [{"from_unit": "strip", "to_unit": "tablet", "multiplier": "10"}],
        },
    ).json()

    lot = client.post(
        "/api/v1/inventory/lots",
        headers=manager,
        json={
            "medication_id": medication["id"],
            "quantity": "3",
            "canonical_unit": "strip",
        },
    ).json()

    return {"profile": profile, "medication": medication, "lot": lot, "headers": manager}


@pytest.fixture()
def fixed_regimen(client: TestClient, household: dict[str, Any]) -> dict[str, Any]:
    start = datetime.now(UTC) - timedelta(days=1)
    response = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {"kind": "fixed", "local_times": ["08:00", "20:00"]},
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "start_at": start.isoformat(),
        },
    )
    assert response.status_code == 201, response.text
    return response.json()
