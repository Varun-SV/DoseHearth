"""The reminder worker must not hold a write transaction across delivery I/O.

``_notification_tick`` used to advance reminders and deliver notifications in
one transaction. Advancement takes ``FOR UPDATE`` locks on every regimen in the
household — the rows ``record_dose`` needs — and on SQLite it holds the single
write lane. Delivery then makes outbound HTTP and SMTP calls that block for
their full timeout, up to ``limit`` times per run, so one unreachable recipient
stalled dose recording for as long as it took every call to give up.

These tests run against a real SQLite *file* rather than the shared in-memory
engine the rest of the suite uses. ``StaticPool`` routes every session through
one connection, so it cannot show lock contention at all; a file lets an
independent connection ask, at the exact moment a delivery is in flight,
whether the write lane is free.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from dosehearth import db, notification_delivery
from dosehearth.models import CaregiverAlert, NotificationDelivery
from dosehearth.notification_delivery import (
    CLAIM_LEASE,
    MAX_ATTEMPTS,
    process_notification_deliveries,
)

WEBHOOK_URL = "https://hooks.example.test/dosehearth"


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """Override the in-memory fixture with a file-backed database.

    The background worker is disabled so the only ticks are the ones a test
    asks for, and nothing races the probe.
    """

    monkeypatch.setenv("DOSEHEARTH_REMINDER_WORKER", "false")
    engine = db.create_db_engine(f"sqlite+pysqlite:///{tmp_path / 'dosehearth.sqlite3'}")
    db.configure(engine)
    # These tests exercise transaction boundaries through MockTransport, not
    # live DNS. Pin the synthetic .test hostname to a public test address so
    # outbound interception stays independent of a resolver or network.
    monkeypatch.setattr(
        notification_delivery,
        "resolve_pinned_address",
        lambda _hostname, _port: "1.1.1.1",
    )

    from dosehearth.api import app

    with TestClient(app) as test_client:
        yield test_client

    engine.dispose()


def _database_path() -> str:
    path = db.get_engine().url.database
    assert path is not None
    return path


def _write_lane_is_free() -> bool:
    """Can a connection that shares nothing with the server start a write?

    ``BEGIN IMMEDIATE`` is what any concurrent writer — ``record_dose``
    included — must take. With ``busy_timeout`` at zero it fails immediately
    rather than waiting, so the answer is deterministic.
    """

    probe = sqlite3.connect(_database_path(), timeout=0, isolation_level=None)
    try:
        probe.execute("PRAGMA busy_timeout=0")
        probe.execute("BEGIN IMMEDIATE")
        probe.execute("ROLLBACK")
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        probe.close()


def _escalating_regimen(
    client: TestClient, household: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """A regimen with one occurrence already overdue past its escalation."""

    variant_id = uuid4()
    rule_id = uuid4()
    scheduled_at = datetime.now(UTC) - timedelta(minutes=20)
    response = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule": {
                "version": 2,
                "dose_variants": [
                    {
                        "variant_id": str(variant_id),
                        "label": "One tablet",
                        "prescribed_quantity": "1",
                        "prescribed_unit": "tablet",
                        "inventory_quantity": "1",
                        "inventory_unit": "tablet",
                    }
                ],
                "rules": [
                    {
                        "kind": "elapsed_interval",
                        "rule_id": str(rule_id),
                        "dose_variant_id": str(variant_id),
                        "anchor_utc": scheduled_at.isoformat(),
                        "every_minutes": str(60 * 24 * 30),
                    }
                ],
            },
            "home_timezone": "UTC",
            "timezone_behavior": "elapsed",
            "start_at": (scheduled_at - timedelta(minutes=1)).isoformat(),
            "reminder_policy": {
                "due_grace_minutes": 5,
                "re_alert_interval_minutes": 10,
                "max_re_alerts": 2,
                "escalation_after_minutes": 10,
                "channels": ["in_app", "webhook"],
            },
        },
    )
    assert response.status_code == 201, response.text
    regimen = response.json()
    schedule = client.get(
        "/api/v1/schedule",
        headers=household["headers"],
        params={
            "window_start": (scheduled_at - timedelta(hours=1)).isoformat(),
            "window_end": (scheduled_at + timedelta(hours=1)).isoformat(),
        },
    )
    assert schedule.status_code == 200, schedule.text
    occurrence = next(
        item for item in schedule.json() if item["regimen_id"] == regimen["id"]
    )
    return regimen, occurrence


def _configure_webhook(client: TestClient, household: dict[str, Any]) -> None:
    response = client.post(
        "/api/v1/reminders/settings",
        headers=household["headers"],
        json={
            "webhook_enabled": True,
            "webhook_url": WEBHOOK_URL,
            "webhook_secret": "hook-secret",
        },
    )
    assert response.status_code == 200, response.text


def _tick_through(
    monkeypatch: pytest.MonkeyPatch, transport: httpx.MockTransport
) -> list[Any]:
    """Run the real ``_notification_tick`` with outbound calls intercepted.

    Only the HTTP client is substituted; the transaction structure under test
    is the production one.
    """

    from dosehearth import api, notification_delivery

    def deliver(**kwargs: Any) -> Any:
        with httpx.Client(transport=transport) as outbound:
            return notification_delivery.process_notification_deliveries(
                http_client=outbound, **kwargs
            )

    results: list[Any] = []

    def deliver_and_record(**kwargs: Any) -> Any:
        result = deliver(**kwargs)
        results.append(result)
        return result

    monkeypatch.setattr(api, "process_notification_deliveries", deliver_and_record)
    api._notification_tick()
    return results


def test_delivery_io_runs_with_no_write_transaction_held(
    client: TestClient,
    household: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The tick's advancement is committed before the first byte goes out."""

    _configure_webhook(client, household)
    _escalating_regimen(client, household)

    observed: list[bool] = []
    alerts_visible: list[int] = []

    def handler(_request: httpx.Request) -> httpx.Response:
        observed.append(_write_lane_is_free())
        # The alert this delivery belongs to was written by the advancement
        # phase. Reading it from an unrelated connection proves that phase
        # committed rather than merely flushed.
        probe = sqlite3.connect(_database_path(), timeout=0)
        try:
            alerts_visible.append(
                probe.execute("SELECT COUNT(*) FROM caregiver_alerts").fetchone()[0]
            )
        finally:
            probe.close()
        return httpx.Response(204)

    _tick_through(monkeypatch, httpx.MockTransport(handler))

    assert observed == [True], "a write transaction was held across delivery I/O"
    assert alerts_visible == [1]

    with db.session_scope() as session:
        delivery = session.scalars(select(NotificationDelivery)).one()
        assert delivery.status == "delivered"
        assert delivery.attempts == 1


def test_a_dose_can_be_recorded_while_a_delivery_is_in_flight(
    client: TestClient,
    household: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The property the boundary exists for: an unreachable recipient holding
    a connection open must not stop a caregiver from logging a dose."""

    _configure_webhook(client, household)
    regimen, occurrence = _escalating_regimen(client, household)

    recorded: list[tuple[int, str]] = []
    outbound_calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal outbound_calls
        outbound_calls += 1
        dose = client.post(
            "/api/v1/doses",
            headers=household["headers"],
            json={
                "regimen_id": regimen["id"],
                "occurrence_id": occurrence["occurrence_id"],
                "scheduled_at": occurrence["scheduled_at"],
                "expected_revision": 0,
                "action": "taken",
                "occurred_at": datetime.now(UTC).isoformat(),
                "device_id": str(uuid4()),
                "device_sequence": 1,
            },
        )
        recorded.append((dose.status_code, dose.text))
        return httpx.Response(204)

    _tick_through(monkeypatch, httpx.MockTransport(handler))

    assert [status for status, _ in recorded] == [201], (
        f"record_dose was blocked by delivery I/O: {recorded}"
    )
    # The dose landed *during* the outbound call, not after it failed: the
    # webhook request was actually issued, so the two genuinely overlapped.
    assert outbound_calls == 1

    # The run reports no delivery, and that is correct rather than a miscount:
    # recording the dose resolved the caregiver alert, which cancels its
    # pending deliveries, so by the time this attempt's outcome is written the
    # row is no longer pending and the ownership check declines to stamp
    # "delivered" over "cancelled".
    with db.session_scope() as session:
        delivery = session.scalars(select(NotificationDelivery)).one()
        assert delivery.status == "cancelled"


def test_claiming_leases_the_row_before_the_attempt(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """The claim is durable before the network call, so a process that dies
    mid-attempt neither retries immediately nor strands the delivery."""

    _configure_webhook(client, household)
    _escalating_regimen(client, household)
    advanced = client.post("/api/v1/reminders/advance", headers=household["headers"])
    assert advanced.status_code == 200, advanced.text

    moment = datetime.now(UTC)
    seen: list[tuple[int, datetime]] = []

    def handler(_request: httpx.Request) -> httpx.Response:
        probe = sqlite3.connect(_database_path(), timeout=0)
        try:
            attempts, next_attempt_at = probe.execute(
                "SELECT attempts, next_attempt_at FROM notification_deliveries"
            ).fetchone()
        finally:
            probe.close()
        seen.append((attempts, next_attempt_at))
        return httpx.Response(204)

    with httpx.Client(transport=httpx.MockTransport(handler)) as outbound:
        result = process_notification_deliveries(now=moment, http_client=outbound)

    assert result.delivered == 1
    assert len(seen) == 1
    attempts, next_attempt_at = seen[0]
    assert attempts == 1, "the attempt was not burned before the network call"
    leased_until = datetime.fromisoformat(next_attempt_at).replace(tzinfo=UTC)
    assert leased_until == moment + CLAIM_LEASE


def test_a_failing_recipient_keeps_its_backoff_and_retry_ceiling(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """Retry semantics survive the split: one attempt per run, exponential
    backoff between them, and a terminal failure at the ceiling."""

    _configure_webhook(client, household)
    _escalating_regimen(client, household)
    advanced = client.post("/api/v1/reminders/advance", headers=household["headers"])
    assert advanced.status_code == 200, advanced.text

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    transport = httpx.MockTransport(handler)
    moment = datetime.now(UTC)
    for attempt in range(1, MAX_ATTEMPTS + 1):
        with httpx.Client(transport=transport) as outbound:
            result = process_notification_deliveries(now=moment, http_client=outbound)
        assert result.failed == 1, f"attempt {attempt} did not run"
        with db.session_scope() as session:
            delivery = session.scalars(select(NotificationDelivery)).one()
            assert delivery.attempts == attempt
            if attempt < MAX_ATTEMPTS:
                assert delivery.status == "pending"
                expected = min(60, 2 ** (attempt - 1))
                assert delivery.next_attempt_at == moment + timedelta(minutes=expected)
            else:
                assert delivery.status == "failed"
        # Advance past the backoff the run just scheduled.
        moment = moment + timedelta(minutes=61)

    with httpx.Client(transport=transport) as outbound:
        exhausted = process_notification_deliveries(now=moment, http_client=outbound)
    assert exhausted.attempted == 0, "a failed delivery was retried past the ceiling"


def test_an_alert_resolved_before_the_run_is_cancelled_without_calling_out(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """Cancellation is decided in the claim transaction, so a resolved alert
    costs no network call at all."""

    _configure_webhook(client, household)
    _escalating_regimen(client, household)
    advanced = client.post("/api/v1/reminders/advance", headers=household["headers"])
    assert advanced.status_code == 200, advanced.text

    with db.session_scope() as session:
        alert = session.scalars(select(CaregiverAlert)).one()
        alert.status = "resolved"

    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(204)

    with httpx.Client(transport=httpx.MockTransport(handler)) as outbound:
        result = process_notification_deliveries(http_client=outbound)

    assert calls == []
    assert result.cancelled == 1
    assert result.attempted == 1
    with db.session_scope() as session:
        delivery = session.scalars(select(NotificationDelivery)).one()
        assert delivery.status == "cancelled"
        assert delivery.attempts == 0


def test_a_stale_worker_cannot_record_over_a_newer_attempt(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """The ownership fence.

    A worker whose lease lapses mid-attempt must not write its outcome
    afterwards. The newer attempt owns the row; stamping an older result over
    it would retire a delivery the live attempt has not finished with.

    The second attempt here *fails*, so the row is still ``pending`` when the
    stalled worker returns. That matters: the status check alone cannot catch
    this case, so the attempt fence is the only thing standing between a stale
    "delivered" and a delivery that silently stops retrying.
    """

    _configure_webhook(client, household)
    _escalating_regimen(client, household)
    assert client.post(
        "/api/v1/reminders/advance", headers=household["headers"]
    ).status_code == 200

    moment = datetime.now(UTC)

    # Claim once, as a worker that is about to stall would.
    with db.session_scope() as session:
        stale_plan, _, _ = notification_delivery._claim_next_delivery(
            session, moment, skip=set()
        )
    assert stale_plan is not None
    assert stale_plan.attempts == 1

    # Its lease lapses; a second worker claims the row and its attempt fails.
    after_lease = moment + CLAIM_LEASE + timedelta(seconds=1)
    with httpx.Client(
        transport=httpx.MockTransport(lambda _request: httpx.Response(503))
    ) as outbound:
        second = process_notification_deliveries(now=after_lease, http_client=outbound)
    assert second.failed == 1

    with db.session_scope() as session:
        row = session.scalars(select(NotificationDelivery)).one()
        assert row.status == "pending"
        assert row.attempts == 2
        scheduled_retry = row.next_attempt_at

    # The stalled worker finally returns and reports success for attempt 1.
    with db.session_scope() as session:
        recorded = notification_delivery.record_delivery_outcome(
            session, stale_plan, after_lease, None
        )
    assert recorded is False

    with db.session_scope() as session:
        row = session.scalars(select(NotificationDelivery)).one()
        assert row.status == "pending", (
            "a stale worker retired a delivery whose newer attempt had failed"
        )
        assert row.attempts == 2
        assert row.next_attempt_at == scheduled_retry
        assert row.delivered_at is None


def test_a_delivery_that_died_at_the_ceiling_is_retired_without_another_send(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """A worker that dies mid-attempt leaves the row pending with its attempt
    already burned. If the claim path only checked the ceiling when recording
    an outcome, that row would be picked up again and contact the recipient a
    sixth time -- the ceiling would bound recorded outcomes but not real sends.
    """

    _configure_webhook(client, household)
    _escalating_regimen(client, household)
    assert client.post(
        "/api/v1/reminders/advance", headers=household["headers"]
    ).status_code == 200

    # Simulate the crash: the row is pending, due, and has already used every
    # attempt the ceiling allows.
    with db.session_scope() as session:
        row = session.scalars(select(NotificationDelivery)).one()
        row.attempts = MAX_ATTEMPTS
        row.status = "pending"
        row.next_attempt_at = datetime.now(UTC) - timedelta(minutes=1)

    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(204)

    with httpx.Client(transport=httpx.MockTransport(handler)) as outbound:
        result = process_notification_deliveries(http_client=outbound)

    assert calls == [], "a delivery past the ceiling was sent again"
    assert result.failed == 1
    assert result.delivered == 0

    with db.session_scope() as session:
        row = session.scalars(select(NotificationDelivery)).one()
        assert row.status == "failed"
        assert row.attempts == MAX_ATTEMPTS

    # And it stays terminal on the next run.
    with httpx.Client(transport=httpx.MockTransport(handler)) as outbound:
        again = process_notification_deliveries(http_client=outbound)
    assert again.attempted == 0
    assert calls == []


def test_each_delivery_is_claimed_and_leased_for_its_own_attempt(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """Claims are per-row, so a lease covers exactly one network call.

    Leasing a whole batch and then sending sequentially let the batch outlive
    its own lease: 100 rows at a 15s timeout is 25 minutes against a 5-minute
    lease, after which a second worker could resend rows still in flight.
    """

    _configure_webhook(client, household)
    _escalating_regimen(client, household)
    assert client.post(
        "/api/v1/reminders/advance", headers=household["headers"]
    ).status_code == 200

    moment = datetime.now(UTC)
    leases_seen: list[tuple[int, datetime]] = []

    def handler(_request: httpx.Request) -> httpx.Response:
        probe = sqlite3.connect(_database_path(), timeout=0)
        try:
            for attempts, next_attempt_at in probe.execute(
                "SELECT attempts, next_attempt_at FROM notification_deliveries"
                " WHERE status = 'pending'"
            ).fetchall():
                leases_seen.append(
                    (attempts, datetime.fromisoformat(next_attempt_at).replace(tzinfo=UTC))
                )
        finally:
            probe.close()
        return httpx.Response(204)

    with httpx.Client(transport=httpx.MockTransport(handler)) as outbound:
        result = process_notification_deliveries(now=moment, http_client=outbound)

    assert result.delivered == 1
    # Exactly one row was under lease while the call was in flight, and its
    # lease is this attempt's, not a batch's.
    assert leases_seen == [(1, moment + CLAIM_LEASE)]
