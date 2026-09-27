"""Reminder actions and caregiver escalation stay distinct from dose state."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from dosehearth import db
from dosehearth.models import (
    CaregiverAlert,
    NotificationDelivery,
    NotificationSettings,
    PushSubscription,
)
from dosehearth.notification_delivery import (
    _deliver_smtp,
    process_notification_deliveries,
    register_push_provider_token,
)


@pytest.mark.parametrize("security", ["tls", "starttls", "none"])
def test_single_household_smtp_preserves_message_and_tls_hostname(monkeypatch, security) -> None:
    monkeypatch.setenv("DOSEHEARTH_DEPLOYMENT_MODE", "single_household")
    sent = []

    class SMTP:
        def __init__(self, **kwargs):
            self._host = ""

        def connect(self, host, port):
            assert host == self._host == "mail.example.com"
            return 220, b"Welcome to the mail server"

        def starttls(self, *, context):
            assert self._host == "mail.example.com"
            assert context.check_hostname

        def send_message(self, message):
            assert isinstance(message, EmailMessage)
            sent.append(message)

        def quit(self):
            return 221, b"Bye"

    monkeypatch.setattr("dosehearth.notification_delivery.smtplib.SMTP", SMTP)
    monkeypatch.setattr("dosehearth.notification_delivery.smtplib.SMTP_SSL", SMTP)
    settings = NotificationSettings(
        household_id=uuid4(),
        smtp_enabled=True,
        smtp_host="mail.example.com",
        smtp_port=587,
        smtp_security=security,
        smtp_from_address="sender@example.com",
    )
    alert = CaregiverAlert(id=uuid4())
    _deliver_smtp(settings, "recipient@example.com", alert)
    assert len(sent) == 1
    assert sent[0]["To"] == "recipient@example.com"
    assert str(alert.id) in sent[0].get_content()


def _regimen(
    client: TestClient,
    household: dict[str, Any],
    *,
    channels: list[str] | None = None,
    anchor: datetime | None = None,
    acknowledge_concurrent: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    variant_id = uuid4()
    rule_id = uuid4()
    scheduled_at = anchor or datetime.now(UTC) - timedelta(minutes=20)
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
            "acknowledge_concurrent": acknowledge_concurrent,
            "reminder_policy": {
                "due_grace_minutes": 5,
                "re_alert_interval_minutes": 10,
                "max_re_alerts": 2,
                "escalation_after_minutes": 10,
                "channels": list(dict.fromkeys(["in_app", *(channels or [])])),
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
    occurrence = next(item for item in schedule.json() if item["regimen_id"] == regimen["id"])
    return regimen, occurrence


def _register_subscription(
    client: TestClient,
    household: dict[str, Any],
    monkeypatch: Any,
    *,
    platform: str,
    handle: str,
) -> None:
    monkeypatch.setattr(
        "dosehearth.routers.reminders.register_push_provider_token",
        lambda *_args, **_kwargs: handle,
    )
    response = client.post(
        "/api/v1/reminders/push-subscriptions/register",
        headers=household["headers"],
        json={
            "device_id": str(uuid4()),
            "platform": platform,
            "provider_token": "transient-provider-token-for-tests",
        },
    )
    assert response.status_code == 200, response.text


def test_snooze_is_idempotent_and_does_not_resolve_a_dose(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    regimen, occurrence = _regimen(client, household)
    occurred_at = datetime.now(UTC)
    payload = {
        "event_id": str(uuid4()),
        "regimen_id": regimen["id"],
        "occurrence_id": occurrence["occurrence_id"],
        "scheduled_at": occurrence["scheduled_at"],
        "expected_revision": 0,
        "interaction": "snoozed",
        "snooze_until": (occurred_at + timedelta(minutes=12)).isoformat(),
        "occurred_at": occurred_at.isoformat(),
        "device_id": str(uuid4()),
        "device_sequence": 1,
    }
    first = client.post(
        "/api/v1/reminders/interactions",
        headers=household["headers"],
        json=payload,
    )
    assert first.status_code == 201, first.text
    assert first.json()["state_status"] == "snoozed"
    assert first.json()["revision"] == 1
    assert first.json()["duplicate"] is False

    replay = client.post(
        "/api/v1/reminders/interactions",
        headers=household["headers"],
        json=payload,
    )
    assert replay.status_code == 201, replay.text
    assert replay.json()["duplicate"] is True

    replay_with_new_sequence = client.post(
        "/api/v1/reminders/interactions",
        headers=household["headers"],
        # UTC resolution is metadata, not logical identity. A tzdb update may
        # move the same nominal slot without making a durable native retry a
        # different interaction.
        json={
            **payload,
            "device_sequence": 2,
            "scheduled_at": (
                datetime.fromisoformat(occurrence["scheduled_at"]) + timedelta(minutes=30)
            ).isoformat(),
        },
    )
    assert replay_with_new_sequence.status_code == 201, replay_with_new_sequence.text
    assert replay_with_new_sequence.json()["id"] == payload["event_id"]
    assert replay_with_new_sequence.json()["duplicate"] is True
    assert client.get("/api/v1/doses", headers=household["headers"]).json() == []

    changed = {**payload, "interaction": "dismissed", "snooze_until": None}
    conflict = client.post(
        "/api/v1/reminders/interactions",
        headers=household["headers"],
        json=changed,
    )
    assert conflict.status_code == 409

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
    assert dose.status_code == 201, dose.text
    assert dose.json()["action"] == "taken"


def test_escalation_queues_every_selected_channel_and_inbox(
    client: TestClient,
    household: dict[str, Any],
    monkeypatch: Any,
) -> None:
    settings = client.post(
        "/api/v1/reminders/settings",
        headers=household["headers"],
        json={
            "relay_mode": "self_hosted",
            "relay_url": "http://relay.internal.example/wake",
            "relay_token": "relay-secret",
            "smtp_enabled": True,
            "smtp_host": "smtp.internal.example",
            "smtp_from_address": "dosehearth@example.test",
            "smtp_recipients": ["caregiver@example.test"],
            "webhook_enabled": True,
            "webhook_url": "https://hooks.example.test/dosehearth",
            "webhook_secret": "webhook-secret",
        },
    )
    assert settings.status_code == 200, settings.text
    assert settings.json()["relay_token_configured"] is True
    assert "relay_token" not in settings.json()
    assert settings.json()["smtp_password_configured"] is False
    assert settings.json()["webhook_secret_configured"] is True

    _register_subscription(
        client,
        household,
        monkeypatch,
        platform="android",
        handle="opaque-device-handle-001",
    )
    regimen, occurrence = _regimen(
        client,
        household,
        channels=["in_app", "push", "smtp", "webhook"],
    )

    advanced = client.post("/api/v1/reminders/advance", headers=household["headers"])
    assert advanced.status_code == 200, advanced.text
    assert advanced.json()["alerts_created"] == 1
    assert advanced.json()["deliveries_queued"] == 3

    inbox = client.get("/api/v1/reminders/inbox", headers=household["headers"])
    assert inbox.status_code == 200
    assert len(inbox.json()) == 1
    alert = inbox.json()[0]
    assert alert["occurrence_id"] == occurrence["occurrence_id"]
    assert alert["regimen_id"] == regimen["id"]
    assert alert["status"] == "open"

    deliveries = client.get("/api/v1/reminders/deliveries", headers=household["headers"])
    assert deliveries.status_code == 200
    assert {item["channel"] for item in deliveries.json()} == {
        "push",
        "smtp",
        "webhook",
    }

    acknowledged = client.post(
        f"/api/v1/reminders/inbox/{alert['id']}/acknowledge",
        headers=household["headers"],
    )
    assert acknowledged.status_code == 200
    assert acknowledged.json()["status"] == "acknowledged"

    snooze_at = datetime.now(UTC)
    snooze_payload = {
        "regimen_id": regimen["id"],
        "occurrence_id": occurrence["occurrence_id"],
        "scheduled_at": occurrence["scheduled_at"],
        "interaction": "snoozed",
        "snooze_until": (snooze_at + timedelta(minutes=10)).isoformat(),
        "occurred_at": snooze_at.isoformat(),
        "device_id": str(uuid4()),
        "device_sequence": 1,
    }
    stale_snooze = client.post(
        "/api/v1/reminders/interactions",
        headers=household["headers"],
        json={
            **snooze_payload,
            "event_id": str(uuid4()),
            "expected_revision": 1,
        },
    )
    assert stale_snooze.status_code == 409

    current_snooze = client.post(
        "/api/v1/reminders/interactions",
        headers=household["headers"],
        json={
            **snooze_payload,
            "event_id": str(uuid4()),
            "expected_revision": 2,
        },
    )
    assert current_snooze.status_code == 201, current_snooze.text
    assert current_snooze.json()["state_status"] == "acknowledged"
    assert current_snooze.json()["next_alert_at"] is None


def test_removing_a_recipient_cancels_their_pending_smtp_delivery(
    client: TestClient,
    household: dict[str, Any],
    monkeypatch: Any,
) -> None:
    """The delivery worker itself re-checks a row's recipient against the
    current settings before sending, independently of the settings endpoint
    already cancelling deliveries for a removed recipient at update time
    (see test_removing_an_smtp_recipient_cancels_their_pending_delivery).
    A row that still reaches the worker as "pending" despite the recipient
    no longer being configured -- for example one written before that
    endpoint-level cancellation existed, or reinstated by a retry -- must
    not be sent once the address is no longer configured, or a former
    recipient can receive an alert despite having been removed."""

    settings = client.post(
        "/api/v1/reminders/settings",
        headers=household["headers"],
        json={
            "smtp_enabled": True,
            "smtp_host": "smtp.internal.example",
            "smtp_from_address": "dosehearth@example.test",
            "smtp_recipients": ["keep@example.test", "remove@example.test"],
        },
    )
    assert settings.status_code == 200, settings.text
    _regimen(client, household, channels=["smtp"])
    advanced = client.post("/api/v1/reminders/advance", headers=household["headers"])
    assert advanced.status_code == 200, advanced.text
    assert advanced.json()["deliveries_queued"] == 2

    updated = client.post(
        "/api/v1/reminders/settings",
        headers=household["headers"],
        json={"smtp_recipients": ["keep@example.test"]},
    )
    assert updated.status_code == 200, updated.text

    # The settings endpoint already cancelled this row; reinstate it as
    # pending to exercise the worker's own, independent defense.
    with db.session_scope() as session:
        removed_delivery = session.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.recipient_key == "remove@example.test"
            )
        )
        assert removed_delivery is not None
        assert removed_delivery.status == "cancelled"
        removed_delivery.status = "pending"
        removed_delivery.last_error = None

    sent: list[str] = []
    monkeypatch.setattr(
        "dosehearth.notification_delivery._deliver_smtp",
        lambda settings, recipient, alert: sent.append(recipient),
    )
    result = process_notification_deliveries(session_factory=db.session_scope)
    with db.session_scope() as session:
        statuses = {
            item.recipient_key: item.status
            for item in session.scalars(select(NotificationDelivery))
        }
    assert sent == ["keep@example.test"]
    assert result.delivered == 1
    assert result.cancelled == 1
    assert statuses == {
        "keep@example.test": "delivered",
        "remove@example.test": "cancelled",
    }


def test_advance_recovers_occurrences_missed_during_a_long_outage(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """advance_reminders looks back only 8 days by default. If the reminder
    worker was down longer than that, an occurrence from early in the outage
    must still be recovered on the next tick rather than silently skipped
    forever because it fell outside every future 8-day window too."""

    from dosehearth import db
    from dosehearth.models import Household
    from dosehearth.services import advance_reminders

    now = datetime.now(UTC)
    outage_start = now - timedelta(days=11)
    missed_occurrence_at = now - timedelta(days=10)

    with db.session_scope() as session:
        household_row = session.scalars(select(Household)).one()
        household_id = household_row.id
        # Simulate a successful tick right before the outage began, so a
        # watermark exists for the recovery tick to widen against.
        advance_reminders(session, household_id, now=outage_start)
        assert household_row.reminders_advanced_through == outage_start

    _regimen(client, household, anchor=missed_occurrence_at)

    advanced = client.post("/api/v1/reminders/advance", headers=household["headers"])
    assert advanced.status_code == 200, advanced.text
    assert advanced.json()["alerts_created"] == 1

    inbox = client.get("/api/v1/reminders/inbox", headers=household["headers"])
    assert inbox.status_code == 200
    assert len(inbox.json()) == 1


def test_push_and_webhook_leave_the_server_with_opaque_payloads_only(
    client: TestClient,
    household: dict[str, Any],
    monkeypatch: Any,
) -> None:
    client.post(
        "/api/v1/reminders/settings",
        headers=household["headers"],
        json={
            "relay_mode": "hosted_opaque",
            "relay_url": "https://relay.example.test/wake",
            "relay_token": "relay-secret",
            "webhook_enabled": True,
            "webhook_url": "https://hooks.example.test/dosehearth",
            "webhook_secret": "hook-secret",
        },
    )
    _register_subscription(
        client,
        household,
        monkeypatch,
        platform="ios",
        handle="opaque-device-handle-002",
    )
    _regimen(client, household, channels=["push", "webhook"])
    client.post("/api/v1/reminders/advance", headers=household["headers"])

    # Webhook delivery resolves and pins its destination address before
    # connecting (see resolve_pinned_address); the reserved, deliberately
    # unresolvable .example.test domain used throughout this suite would
    # otherwise fail that real DNS lookup, so it's stubbed to a routable
    # address here. The Host header -- which _pinned_request preserves as
    # the real hostname regardless -- is still what MockTransport-received
    # requests are told apart by below, so this is otherwise invisible.
    monkeypatch.setattr(
        "dosehearth.notification_delivery.resolve_pinned_address",
        lambda hostname, port: "203.0.113.10",
    )

    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(204)

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as outbound:
        result = process_notification_deliveries(http_client=outbound)
    assert result.delivered == 2
    assert len(sent) == 2
    for request in sent:
        body = json.loads(request.content)
        serialized = request.content.decode("utf-8")
        assert household["profile"]["display_name"] not in serialized
        assert household["medication"]["exact_wording"] not in serialized
        if request.headers["Host"] == "relay.example.test":
            assert set(body) == {"operation", "wake_event_id", "subscription_handle"}
            assert body["operation"] == "wake"
        else:
            assert request.headers["Host"] == "hooks.example.test"
            assert set(body) == {"created_at", "event_id", "event_type"}
            assert request.headers["X-DoseHearth-Signature-256"].startswith("sha256=")


def test_webhook_url_rejects_a_private_network_destination(
    client: TestClient,
    manager: dict[str, str],
) -> None:
    """In a hosted deployment, any household manager can set this URL, and
    the notification worker later POSTs to it. It must not be usable to
    make that worker reach the server's own private network or a cloud
    metadata endpoint on the tenant's behalf."""

    response = client.post(
        "/api/v1/reminders/settings",
        headers=manager,
        json={
            "webhook_enabled": True,
            "webhook_url": "http://169.254.169.254/latest/meta-data/",
            "webhook_secret": "webhook-secret",
        },
    )
    assert response.status_code == 422
    assert "webhook_url" in response.json()["detail"]


def test_webhook_delivery_rejects_a_dns_rebound_destination(
    client: TestClient,
    household: dict[str, Any],
    monkeypatch: Any,
) -> None:
    """webhook_url passes settings-time validation with any normal-looking
    hostname -- that check has no way to know what the hostname will
    resolve to. If it later resolves to an internal address, whether it
    always did or was repointed after being saved (DNS rebinding), actual
    delivery must still refuse to connect there rather than trusting the
    stored hostname."""

    settings = client.post(
        "/api/v1/reminders/settings",
        headers=household["headers"],
        json={
            "webhook_enabled": True,
            "webhook_url": "https://hooks.example.test/dosehearth",
            "webhook_secret": "hook-secret",
        },
    )
    assert settings.status_code == 200, settings.text
    _regimen(client, household, channels=["webhook"])
    advanced = client.post("/api/v1/reminders/advance", headers=household["headers"])
    assert advanced.status_code == 200, advanced.text

    monkeypatch.setattr(
        "dosehearth.url_validation.socket.getaddrinfo",
        lambda *args, **kwargs: [(None, None, None, "", ("127.0.0.1", 443))],
    )

    reached = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal reached
        reached = True
        return httpx.Response(204)

    with httpx.Client(transport=httpx.MockTransport(handler)) as outbound:
        result = process_notification_deliveries(
            session_factory=db.session_scope,
            http_client=outbound,
        )

    assert reached is False
    assert result.delivered == 0
    assert result.failed == 1
    with db.session_scope() as session:
        delivery = session.scalars(
            select(NotificationDelivery).where(NotificationDelivery.channel == "webhook")
        ).one()
        assert delivery.status == "pending"
        assert "loopback" in delivery.last_error


def test_single_household_relay_url_and_smtp_host_permit_private_destinations(
    client: TestClient,
    manager: dict[str, str],
) -> None:
    """A self-hosted push relay or mail server legitimately lives on the
    household's own network in a single-household deployment, where that
    network and the server's are the same thing -- so, unlike webhook_url,
    neither is restricted to non-internal addresses here."""

    response = client.post(
        "/api/v1/reminders/settings",
        headers=manager,
        json={
            "relay_mode": "self_hosted",
            "relay_url": "http://127.0.0.1:9000/wake",
            "smtp_host": "127.0.0.1",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["relay_url"] == "http://127.0.0.1:9000/wake"
    assert response.json()["smtp_host"] == "127.0.0.1"


def test_multi_household_relay_url_rejects_a_private_network_destination(
    client: TestClient,
    manager: dict[str, str],
    monkeypatch: Any,
) -> None:
    """relay_url is tenant-controlled, but in a shared multi-household
    deployment the network it can reach is the operator's, not the
    tenant's own -- the same reasoning that already restricts webhook_url,
    now applied here too."""

    monkeypatch.setenv("DOSEHEARTH_DEPLOYMENT_MODE", "multi_household")

    response = client.post(
        "/api/v1/reminders/settings",
        headers=manager,
        json={
            "relay_mode": "self_hosted",
            "relay_url": "http://169.254.169.254/latest/meta-data/",
        },
    )
    assert response.status_code == 422
    assert "relay_url" in response.json()["detail"]


def test_multi_household_smtp_host_rejects_a_private_network_destination(
    client: TestClient,
    manager: dict[str, str],
    monkeypatch: Any,
) -> None:
    """Same tenant-egress boundary as relay_url, applied to smtp_host: a
    tenant's SMTP configuration must not be usable to probe the shared
    server's own network in multi-household mode."""

    monkeypatch.setenv("DOSEHEARTH_DEPLOYMENT_MODE", "multi_household")

    response = client.post(
        "/api/v1/reminders/settings",
        headers=manager,
        json={"smtp_host": "127.0.0.1"},
    )
    assert response.status_code == 422
    assert "smtp_host" in response.json()["detail"]


def test_multi_household_smtp_delivery_rejects_a_dns_rebound_destination(
    client: TestClient,
    household: dict[str, Any],
    monkeypatch: Any,
) -> None:
    """Closes the same DNS-rebinding gap for smtp_host in multi-household
    mode that webhook delivery already closes: a hostname that resolves
    to an internal address at actual send time must not be connected to,
    even though it passed settings-time validation."""

    monkeypatch.setenv("DOSEHEARTH_DEPLOYMENT_MODE", "multi_household")

    settings = client.post(
        "/api/v1/reminders/settings",
        headers=household["headers"],
        json={
            "smtp_enabled": True,
            "smtp_host": "smtp.example.test",
            "smtp_from_address": "dosehearth@example.test",
            "smtp_recipients": ["keep@example.test"],
        },
    )
    assert settings.status_code == 200, settings.text
    _regimen(client, household, channels=["smtp"])
    advanced = client.post("/api/v1/reminders/advance", headers=household["headers"])
    assert advanced.status_code == 200, advanced.text

    monkeypatch.setattr(
        "dosehearth.url_validation.socket.getaddrinfo",
        lambda *args, **kwargs: [(None, None, None, "", ("127.0.0.1", 587))],
    )

    result = process_notification_deliveries(session_factory=db.session_scope)

    assert result.delivered == 0
    assert result.failed == 1
    with db.session_scope() as session:
        delivery = session.scalars(
            select(NotificationDelivery).where(NotificationDelivery.channel == "smtp")
        ).one()
        assert delivery.status == "pending"
        assert "loopback" in delivery.last_error


def test_hosted_relay_requires_https(
    client: TestClient,
    manager: dict[str, str],
) -> None:
    response = client.post(
        "/api/v1/reminders/settings",
        headers=manager,
        json={
            "relay_mode": "hosted_opaque",
            "relay_url": "http://relay.example.test/wake",
        },
    )
    assert response.status_code == 422
    assert "HTTPS" in response.json()["detail"]


def test_switching_an_existing_http_relay_to_hosted_mode_is_revalidated(
    client: TestClient,
    manager: dict[str, str],
) -> None:
    configured = client.post(
        "/api/v1/reminders/settings",
        headers=manager,
        json={
            "relay_mode": "self_hosted",
            "relay_url": "http://relay.lan/v1/device",
        },
    )
    assert configured.status_code == 200

    switched = client.post(
        "/api/v1/reminders/settings",
        headers=manager,
        json={"relay_mode": "hosted_opaque"},
    )
    assert switched.status_code == 422
    assert "HTTPS" in switched.json()["detail"]


def test_rotating_the_relay_token_invalidates_existing_subscriptions(
    client: TestClient,
    household: dict[str, Any],
    monkeypatch: Any,
) -> None:
    """A relay handle is owned by a hash of the bearer token used to
    register it. Replacing the token with the mode and URL unchanged must
    still invalidate existing subscriptions, or wake requests signed with
    the new token can no longer reach those handles."""

    configured = client.post(
        "/api/v1/reminders/settings",
        headers=household["headers"],
        json={
            "relay_mode": "self_hosted",
            "relay_url": "http://relay.internal.example/wake",
            "relay_token": "relay-secret-one",
        },
    )
    assert configured.status_code == 200, configured.text

    device_id = str(uuid4())
    monkeypatch.setattr(
        "dosehearth.routers.reminders.register_push_provider_token",
        lambda *_args, **_kwargs: "opaque-handle",
    )
    registered = client.post(
        "/api/v1/reminders/push-subscriptions/register",
        headers=household["headers"],
        json={
            "device_id": device_id,
            "platform": "android",
            "provider_token": "transient-provider-token-for-tests",
        },
    )
    assert registered.status_code == 200, registered.text

    status_before = client.get(
        "/api/v1/reminders/push-registration",
        headers=household["headers"],
        params={"device_id": device_id},
    )
    assert status_before.status_code == 200
    assert status_before.json()["registration_required"] is False

    rotated = client.post(
        "/api/v1/reminders/settings",
        headers=household["headers"],
        json={"relay_token": "relay-secret-two"},
    )
    assert rotated.status_code == 200, rotated.text

    status_after = client.get(
        "/api/v1/reminders/push-registration",
        headers=household["headers"],
        params={"device_id": device_id},
    )
    assert status_after.status_code == 200
    assert status_after.json()["registration_required"] is True


def test_changing_relay_cancels_pending_push_deliveries_for_the_old_relay(
    client: TestClient,
    household: dict[str, Any],
    monkeypatch: Any,
) -> None:
    """A relay change disables the old relay's push subscriptions, but a
    delivery already queued for one of those handles would otherwise still
    be sent -- to whatever relay is now configured. That both leaks the old
    handle to the new provider and silently drops the wake, since the new
    relay does not recognize it. The pending delivery must be cancelled
    along with the subscription that produced it."""

    client.post(
        "/api/v1/reminders/settings",
        headers=household["headers"],
        json={
            "relay_mode": "hosted_opaque",
            "relay_url": "https://relay-a.example.test/wake",
            "relay_token": "relay-a-secret",
        },
    )
    _register_subscription(
        client,
        household,
        monkeypatch,
        platform="ios",
        handle="opaque-device-handle-relay-a",
    )
    _regimen(client, household, channels=["push"])
    advanced = client.post("/api/v1/reminders/advance", headers=household["headers"])
    assert advanced.status_code == 200, advanced.text

    with db.session_scope() as session:
        queued = session.scalars(
            select(NotificationDelivery).where(NotificationDelivery.channel == "push")
        ).one()
        assert queued.status == "pending"
        assert queued.recipient_key == "opaque-device-handle-relay-a"

    switched = client.post(
        "/api/v1/reminders/settings",
        headers=household["headers"],
        json={
            "relay_mode": "hosted_opaque",
            "relay_url": "https://relay-b.example.test/wake",
            "relay_token": "relay-b-secret",
        },
    )
    assert switched.status_code == 200, switched.text

    with db.session_scope() as session:
        delivery = session.scalars(
            select(NotificationDelivery).where(NotificationDelivery.channel == "push")
        ).one()
        assert delivery.status == "cancelled"


def test_removing_an_smtp_recipient_cancels_their_pending_delivery(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """The delivery worker retries a pending row using its own stored
    recipient_key, never rechecking current settings -- a recipient removed
    from the household's SMTP list must not keep receiving mail queued
    before the removal, while a recipient who stays configured is
    unaffected."""

    client.post(
        "/api/v1/reminders/settings",
        headers=household["headers"],
        json={
            "smtp_enabled": True,
            "smtp_host": "smtp.example.test",
            "smtp_from_address": "dosehearth@example.test",
            "smtp_recipients": ["keep@example.test", "remove@example.test"],
        },
    )
    _regimen(client, household, channels=["smtp"])
    advanced = client.post("/api/v1/reminders/advance", headers=household["headers"])
    assert advanced.status_code == 200, advanced.text

    with db.session_scope() as session:
        deliveries = list(
            session.scalars(
                select(NotificationDelivery).where(NotificationDelivery.channel == "smtp")
            )
        )
        assert {item.recipient_key for item in deliveries} == {
            "keep@example.test",
            "remove@example.test",
        }
        assert all(item.status == "pending" for item in deliveries)

    updated = client.post(
        "/api/v1/reminders/settings",
        headers=household["headers"],
        json={"smtp_recipients": ["keep@example.test"]},
    )
    assert updated.status_code == 200, updated.text

    with db.session_scope() as session:
        by_recipient = {
            item.recipient_key: item
            for item in session.scalars(
                select(NotificationDelivery).where(NotificationDelivery.channel == "smtp")
            )
        }
        assert by_recipient["remove@example.test"].status == "cancelled"
        assert by_recipient["keep@example.test"].status == "pending"


def test_webhook_requires_signing_and_smtp_password_is_not_reused_for_new_host(
    client: TestClient,
    manager: dict[str, str],
) -> None:
    unsigned = client.post(
        "/api/v1/reminders/settings",
        headers=manager,
        json={
            "webhook_enabled": True,
            "webhook_url": "https://hooks.example.test/dosehearth",
        },
    )
    assert unsigned.status_code == 422
    assert "HMAC" in unsigned.json()["detail"]

    smtp = client.post(
        "/api/v1/reminders/settings",
        headers=manager,
        json={
            "smtp_enabled": True,
            "smtp_host": "smtp-one.example.test",
            "smtp_username": "dosehearth",
            "smtp_password": "smtp-secret",
            "smtp_from_address": "dosehearth@example.test",
            "smtp_recipients": ["manager@example.test"],
        },
    )
    assert smtp.status_code == 200, smtp.text
    assert smtp.json()["smtp_password_configured"] is True

    changed = client.post(
        "/api/v1/reminders/settings",
        headers=manager,
        json={
            "smtp_enabled": False,
            "smtp_host": "smtp-two.example.test",
            "smtp_password": " ",
        },
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["smtp_password_configured"] is False

    relay = client.post(
        "/api/v1/reminders/settings",
        headers=manager,
        json={
            "relay_mode": "self_hosted",
            "relay_url": "https://relay-one.example.test/v1",
            "relay_token": "relay-secret",
        },
    )
    assert relay.status_code == 200
    moved_relay = client.post(
        "/api/v1/reminders/settings",
        headers=manager,
        json={
            "relay_url": "https://relay-two.example.test/v1",
            "relay_token": " ",
        },
    )
    assert moved_relay.status_code == 200
    assert moved_relay.json()["relay_token_configured"] is False

    webhook = client.post(
        "/api/v1/reminders/settings",
        headers=manager,
        json={
            "webhook_enabled": True,
            "webhook_url": "https://hooks-one.example.test/v1",
            "webhook_secret": "webhook-secret",
        },
    )
    assert webhook.status_code == 200
    moved_webhook = client.post(
        "/api/v1/reminders/settings",
        headers=manager,
        json={
            "webhook_enabled": False,
            "webhook_url": "https://hooks-two.example.test/v1",
            "webhook_secret": " ",
        },
    )
    assert moved_webhook.status_code == 200
    assert moved_webhook.json()["webhook_secret_configured"] is False


def test_smtp_sender_rejects_header_injection(
    client: TestClient,
    manager: dict[str, str],
) -> None:
    response = client.post(
        "/api/v1/reminders/settings",
        headers=manager,
        json={
            "smtp_from_address": "dosehearth@example.test\nBcc: attacker@example.test",
        },
    )
    assert response.status_code == 422


def test_relay_registration_rejects_provider_token_material_as_handle() -> None:
    provider_token = "provider-token-material-that-must-remain-transient"
    settings = NotificationSettings(
        relay_mode="hosted_opaque",
        relay_url="https://relay.example.test/v1/device",
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"subscription_handle": f"opaque-prefix-{provider_token}"},
        )

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as outbound,
        pytest.raises(RuntimeError, match="provider-token material"),
    ):
        register_push_provider_token(
            settings,
            platform="android",
            provider_token=provider_token,
            http_client=outbound,
        )


def test_mobile_exchanges_provider_token_without_persisting_it(
    client: TestClient,
    household: dict[str, Any],
    monkeypatch: Any,
) -> None:
    configured = client.post(
        "/api/v1/reminders/settings",
        headers=household["headers"],
        json={
            "relay_mode": "hosted_opaque",
            "relay_url": "https://relay.example.test/v1/device",
        },
    )
    assert configured.status_code == 200
    device_id = str(uuid4())
    status_response = client.get(
        "/api/v1/reminders/push-registration",
        headers=household["headers"],
        params={"device_id": device_id},
    )
    assert status_response.json() == {
        "enabled": True,
        "relay_mode": "hosted_opaque",
        "registration_required": True,
    }

    provider_token = "provider-token-that-must-not-be-stored-12345"
    observed: dict[str, str] = {}

    def exchange(_settings: Any, *, platform: str, provider_token: str) -> str:
        observed.update(platform=platform, provider_token=provider_token)
        return "opaque-subscription-handle-registered"

    monkeypatch.setattr(
        "dosehearth.routers.reminders.register_push_provider_token",
        exchange,
    )
    response = client.post(
        "/api/v1/reminders/push-subscriptions/register",
        headers=household["headers"],
        json={
            "device_id": device_id,
            "platform": "android",
            "provider_token": provider_token,
        },
    )
    assert response.status_code == 200, response.text
    assert observed == {"platform": "android", "provider_token": provider_token}

    current_status = client.get(
        "/api/v1/reminders/push-registration",
        headers=household["headers"],
        params={"device_id": device_id},
    )
    assert current_status.json()["registration_required"] is False

    moved = client.post(
        "/api/v1/reminders/settings",
        headers=household["headers"],
        json={"relay_url": "https://relay-two.example.test/v1/device"},
    )
    assert moved.status_code == 200
    invalidated_status = client.get(
        "/api/v1/reminders/push-registration",
        headers=household["headers"],
        params={"device_id": device_id},
    )
    assert invalidated_status.json()["registration_required"] is True

    database_path = db.get_engine().url.database
    assert database_path is not None
    database_files = [Path(database_path), Path(f"{database_path}-wal")]
    assert all(
        provider_token.encode() not in path.read_bytes() for path in database_files if path.exists()
    )


def test_push_wake_is_retired_when_its_registering_session_ends(
    client: TestClient,
    household: dict[str, Any],
    monkeypatch: Any,
) -> None:
    configured = client.post(
        "/api/v1/reminders/settings",
        headers=household["headers"],
        json={
            "relay_mode": "self_hosted",
            "relay_url": "http://relay.internal.example/wake",
            "relay_token": "relay-secret",
        },
    )
    assert configured.status_code == 200, configured.text

    handle = "opaque-session-bound-handle"
    _register_subscription(
        client,
        household,
        monkeypatch,
        platform="android",
        handle=handle,
    )
    _regimen(client, household, channels=["push"], acknowledge_concurrent=True)
    advanced = client.post(
        "/api/v1/reminders/advance",
        headers=household["headers"],
    )
    assert advanced.status_code == 200, advanced.text

    with db.session_scope() as session:
        subscription = session.scalar(
            select(PushSubscription).where(PushSubscription.opaque_handle == handle)
        )
        assert subscription is not None
        assert subscription.auth_session_id is not None
        assert (
            session.scalar(
                select(NotificationDelivery).where(
                    NotificationDelivery.channel == "push",
                    NotificationDelivery.recipient_key == handle,
                    NotificationDelivery.status == "pending",
                )
            )
            is not None
        )

    signed_out = client.post(
        "/api/v1/auth/logout",
        headers=household["headers"],
    )
    assert signed_out.status_code == 204, signed_out.text

    unregistered: list[str] = []
    monkeypatch.setattr(
        "dosehearth.notification_delivery.unregister_push_subscription",
        lambda _settings, *, opaque_handle, http_client=None: unregistered.append(opaque_handle),
    )
    result = process_notification_deliveries(session_factory=db.session_scope)
    with db.session_scope() as session:
        subscription = session.scalar(
            select(PushSubscription).where(PushSubscription.opaque_handle == handle)
        )
        delivery = session.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.channel == "push",
                NotificationDelivery.recipient_key == handle,
            )
        )
        assert subscription is not None and subscription.enabled is False
        assert delivery is not None and delivery.status == "cancelled"

    assert result.delivered == 0
    assert result.cancelled == 1
    assert unregistered == [handle]


def test_fixed_configuration_queues_real_destination_and_retires_placeholder(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    _regimen(client, household, channels=["webhook"])
    first_advance = client.post("/api/v1/reminders/advance", headers=household["headers"])
    assert first_advance.status_code == 200
    assert first_advance.json()["deliveries_queued"] == 0
    missing = client.get("/api/v1/reminders/deliveries", headers=household["headers"]).json()
    assert len(missing) == 1
    assert missing[0]["status"] == "failed"
    assert "not configured" in missing[0]["last_error"]

    configured = client.post(
        "/api/v1/reminders/settings",
        headers=household["headers"],
        json={
            "webhook_enabled": True,
            "webhook_url": "https://hooks.example.test/dosehearth",
            "webhook_secret": "test-webhook-signing-secret",
        },
    )
    assert configured.status_code == 200, configured.text
    second_advance = client.post("/api/v1/reminders/advance", headers=household["headers"])
    assert second_advance.status_code == 200
    assert second_advance.json()["deliveries_queued"] == 1

    deliveries = client.get("/api/v1/reminders/deliveries", headers=household["headers"]).json()
    assert {item["status"] for item in deliveries} == {"cancelled", "pending"}
    cancelled = next(item for item in deliveries if item["status"] == "cancelled")
    assert cancelled["last_error"] == "configuration resolved; real destinations queued"


def test_manager_can_retry_only_a_failed_real_delivery(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    client.post(
        "/api/v1/reminders/settings",
        headers=household["headers"],
        json={
            "webhook_enabled": True,
            "webhook_url": "https://hooks.example.test/dosehearth",
            "webhook_secret": "test-webhook-signing-secret",
        },
    )
    _regimen(client, household, channels=["webhook"])
    client.post("/api/v1/reminders/advance", headers=household["headers"])
    delivery = client.get("/api/v1/reminders/deliveries", headers=household["headers"]).json()[0]

    pending_retry = client.post(
        f"/api/v1/reminders/deliveries/{delivery['id']}/retry",
        headers=household["headers"],
    )
    assert pending_retry.status_code == 409

    with db.session_scope() as session:
        row = session.get(NotificationDelivery, UUID(delivery["id"]))
        assert row is not None
        row.status = "failed"
        row.attempts = 5
        row.last_error = "HTTPStatusError: upstream unavailable"

    retried = client.post(
        f"/api/v1/reminders/deliveries/{delivery['id']}/retry",
        headers=household["headers"],
    )
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "pending"
    assert retried.json()["attempts"] == 0
    assert retried.json()["last_error"] is None


def test_changing_webhook_url_cancels_the_pending_delivery_for_the_old_url(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """_deliver_webhook always sends to the current settings.webhook_url,
    ignoring each delivery row's own recipient_key. Without retiring a
    delivery already queued for the old URL, changing the URL would send
    that stale row through the new one too, double-delivering the same
    alert to the replacement endpoint."""

    client.post(
        "/api/v1/reminders/settings",
        headers=household["headers"],
        json={
            "webhook_enabled": True,
            "webhook_url": "https://hooks-old.example.test/dosehearth",
            "webhook_secret": "test-webhook-signing-secret",
        },
    )
    _regimen(client, household, channels=["webhook"])
    advanced = client.post("/api/v1/reminders/advance", headers=household["headers"])
    assert advanced.status_code == 200, advanced.text

    with db.session_scope() as session:
        queued = session.scalars(
            select(NotificationDelivery).where(NotificationDelivery.channel == "webhook")
        ).one()
        assert queued.status == "pending"
        assert queued.recipient_key == "https://hooks-old.example.test/dosehearth"

    switched = client.post(
        "/api/v1/reminders/settings",
        headers=household["headers"],
        json={
            "webhook_url": "https://hooks-new.example.test/dosehearth",
            "webhook_secret": "test-webhook-signing-secret",
        },
    )
    assert switched.status_code == 200, switched.text

    with db.session_scope() as session:
        delivery = session.scalars(
            select(NotificationDelivery).where(NotificationDelivery.channel == "webhook")
        ).one()
        assert delivery.status == "cancelled"


def test_caregiver_attention_inbox_is_profile_capability_scoped(
    client: TestClient,
    household: dict[str, Any],
    monkeypatch: Any,
) -> None:
    invited = client.post(
        "/api/v1/members",
        headers=household["headers"],
        json={
            "login_name": "caregiver",
            "display_name": "Caregiver",
            "role": "caregiver",
            "initial_password": "caregiver-handover-password",
        },
    )
    assert invited.status_code == 201, invited.text
    signed_in = client.post(
        "/api/v1/auth/login",
        json={
            "login_name": "caregiver",
            "password": "caregiver-handover-password",
        },
    )
    caregiver = {"Authorization": f"Bearer {signed_in.json()['access_token']}"}
    changed = client.post(
        "/api/v1/auth/password",
        headers=caregiver,
        json={
            "current_password": "caregiver-handover-password",
            "new_password": "caregiver-private-password",
        },
    )
    assert changed.status_code == 204
    signed_in = client.post(
        "/api/v1/auth/login",
        json={
            "login_name": "caregiver",
            "password": "caregiver-private-password",
        },
    )
    caregiver = {"Authorization": f"Bearer {signed_in.json()['access_token']}"}

    _regimen(client, household)
    client.post("/api/v1/reminders/advance", headers=household["headers"])
    alert = client.get("/api/v1/reminders/inbox", headers=household["headers"]).json()[0]

    assert client.get("/api/v1/reminders/inbox", headers=caregiver).json() == []
    registration_status = client.get(
        "/api/v1/reminders/push-registration",
        headers=caregiver,
        params={"device_id": str(uuid4())},
    )
    assert registration_status.status_code == 200
    assert registration_status.json()["enabled"] is False
    assert (
        client.post(
            f"/api/v1/reminders/inbox/{alert['id']}/acknowledge",
            headers=caregiver,
        ).status_code
        == 404
    )

    granted = client.post(
        f"/api/v1/members/{invited.json()['account_id']}/profile-grants",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "actions": ["view_attention", "acknowledge_attention"],
            "record_categories": ["doses"],
        },
    )
    assert granted.status_code == 200, granted.text
    scoped = client.get("/api/v1/reminders/inbox", headers=caregiver)
    assert scoped.status_code == 200, scoped.text
    assert [item["id"] for item in scoped.json()] == [alert["id"]]
    acknowledged = client.post(
        f"/api/v1/reminders/inbox/{alert['id']}/acknowledge",
        headers=caregiver,
    )
    assert acknowledged.status_code == 200, acknowledged.text
    assert acknowledged.json()["status"] == "acknowledged"

    configured = client.post(
        "/api/v1/reminders/settings",
        headers=household["headers"],
        json={
            "relay_mode": "self_hosted",
            "relay_url": "https://relay.example.test/v1/relay",
        },
    )
    assert configured.status_code == 200, configured.text
    caregiver_handle = "opaque-caregiver-subscription-handle"
    _register_subscription(
        client,
        {"headers": caregiver},
        monkeypatch,
        platform="android",
        handle=caregiver_handle,
    )
    _regimen(
        client,
        household,
        channels=["push"],
        acknowledge_concurrent=True,
    )
    advanced = client.post("/api/v1/reminders/advance", headers=household["headers"])
    assert advanced.status_code == 200, advanced.text
    deliveries = client.get("/api/v1/reminders/deliveries", headers=household["headers"]).json()
    assert any(item["channel"] == "push" and item["status"] == "pending" for item in deliveries)


def test_a_caregivers_default_grant_can_read_and_acknowledge_the_attention_inbox(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """A manager granting a caregiver access to a profile through the
    normal web UI flow, without hand-picking individual actions, must
    still produce the capability caregiver_inbox() and
    _subscription_can_receive() require -- a caregiver is exactly the
    role meant to see and act on caregiver alerts, so the default grant
    for that role must include it rather than leaving the inbox empty
    and acknowledgement forbidden until a manager manually checks an
    unlabeled box."""

    invited = client.post(
        "/api/v1/members",
        headers=household["headers"],
        json={
            "login_name": "caregiver",
            "display_name": "Caregiver",
            "role": "caregiver",
            "initial_password": "caregiver-handover-password",
        },
    )
    assert invited.status_code == 201, invited.text
    signed_in = client.post(
        "/api/v1/auth/login",
        json={"login_name": "caregiver", "password": "caregiver-handover-password"},
    )
    caregiver = {"Authorization": f"Bearer {signed_in.json()['access_token']}"}
    changed = client.post(
        "/api/v1/auth/password",
        headers=caregiver,
        json={
            "current_password": "caregiver-handover-password",
            "new_password": "caregiver-private-password",
        },
    )
    assert changed.status_code == 204
    signed_in = client.post(
        "/api/v1/auth/login",
        json={"login_name": "caregiver", "password": "caregiver-private-password"},
    )
    caregiver = {"Authorization": f"Bearer {signed_in.json()['access_token']}"}

    # No "actions" in the payload -- exactly what the web grant editor
    # submits when a manager accepts the role's suggested defaults.
    granted = client.post(
        f"/api/v1/members/{invited.json()['account_id']}/profile-grants",
        headers=household["headers"],
        json={"profile_id": household["profile"]["id"]},
    )
    assert granted.status_code == 200, granted.text
    assert "view_attention" in granted.json()["grants"][0]["actions"]
    assert "acknowledge_attention" in granted.json()["grants"][0]["actions"]

    _regimen(client, household)
    client.post("/api/v1/reminders/advance", headers=household["headers"])
    alert = client.get("/api/v1/reminders/inbox", headers=household["headers"]).json()[0]

    scoped = client.get("/api/v1/reminders/inbox", headers=caregiver)
    assert scoped.status_code == 200, scoped.text
    assert [item["id"] for item in scoped.json()] == [alert["id"]]
    acknowledged = client.post(
        f"/api/v1/reminders/inbox/{alert['id']}/acknowledge",
        headers=caregiver,
    )
    assert acknowledged.status_code == 200, acknowledged.text
    assert acknowledged.json()["status"] == "acknowledged"


def test_webhook_url_is_rejected_beyond_the_delivery_recipient_column(
    client: TestClient,
    manager: dict[str, str],
) -> None:
    """Escalation copies webhook_url verbatim into
    NotificationDelivery.recipient_key, which is String(512). A longer URL
    used to pass validation and save, then raise a length error inside
    advance_reminders on PostgreSQL -- rolling back that worker tick and
    doing the same on every later one, so the alert was never queued and no
    caregiver was ever told. Rejecting it at the settings endpoint keeps
    what is accepted and what is storable the same thing."""

    too_long = "https://hooks.example.test/" + ("a" * 512)
    assert len(too_long) > 512
    response = client.post(
        "/api/v1/reminders/settings",
        headers=manager,
        json={
            "webhook_enabled": True,
            "webhook_url": too_long,
            "webhook_secret": "webhook-secret",
        },
    )
    assert response.status_code == 422
    assert any(item["loc"][-1] == "webhook_url" for item in response.json()["detail"]), (
        response.text
    )

    # A URL that fits the column is still accepted unchanged.
    fits = "https://hooks.example.test/" + ("a" * 400)
    assert len(fits) <= 512
    accepted = client.post(
        "/api/v1/reminders/settings",
        headers=manager,
        json={
            "webhook_enabled": True,
            "webhook_url": fits,
            "webhook_secret": "webhook-secret",
        },
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["webhook_url"] == fits


def test_escalation_rechecks_dose_state_after_building_the_projection(
    client: TestClient,
    household: dict,
    monkeypatch,
) -> None:
    from dosehearth import services
    from dosehearth.models import CaregiverAlert

    _regimen(client, household)
    project = services.build_schedule

    def resolve_after_projection(session, household_id, *args, **kwargs):
        items = project(session, household_id, *args, **kwargs)
        assert items
        item = items[0]
        services.record_dose(
            session,
            household_id=household_id,
            actor_account_id=None,
            regimen=item.regimen,
            occurrence_id=item.occurrence.occurrence_id,
            occurrence_kind="scheduled",
            rule_id=item.occurrence.rule_id,
            dose_variant_id=None,
            scheduled_at=item.occurrence.scheduled_at,
            expected_revision=0,
            action="taken",
            occurred_at=datetime.now(UTC),
            device_id=uuid4(),
            device_sequence=1,
        )
        return items

    monkeypatch.setattr(services, "build_schedule", resolve_after_projection)
    with db.session_scope() as session:
        from dosehearth.models import Household

        household_id = session.scalar(select(Household.id))
        result = services.advance_reminders(session, household_id)
        assert result.alerts_created == 0
        assert result.deliveries_queued == 0
        assert session.scalar(select(CaregiverAlert.id)) is None
