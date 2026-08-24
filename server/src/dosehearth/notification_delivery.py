"""Retryable outbound delivery for opaque push, SMTP, and webhooks."""

from __future__ import annotations

import hashlib
import hmac
import json
import smtplib
import ssl
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth.models import (
    CaregiverAlert,
    NotificationDelivery,
    NotificationSettings,
)

MAX_ATTEMPTS = 5


@dataclass(frozen=True, slots=True)
class DeliveryRunResult:
    attempted: int
    delivered: int
    failed: int
    cancelled: int


def register_push_provider_token(
    settings: NotificationSettings,
    *,
    platform: str,
    provider_token: str,
    http_client: httpx.Client | None = None,
) -> str:
    """Exchange a platform token for the relay's opaque subscription handle.

    The platform token is forwarded over TLS (mandatory for hosted mode) and is
    never persisted by the household server. Later wake requests contain only
    the returned handle and a random alert ID.
    """

    if settings.relay_mode == "disabled" or not settings.relay_url:
        raise RuntimeError("push relay is not configured")
    headers = {"Content-Type": "application/json"}
    if settings.relay_token:
        headers["Authorization"] = f"Bearer {settings.relay_token}"
    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=15, follow_redirects=False)
    try:
        response = client.post(
            settings.relay_url,
            headers=headers,
            json={
                "operation": "register",
                "platform": platform,
                "provider_token": provider_token,
            },
        )
        response.raise_for_status()
        payload = response.json()
        handle = payload.get("subscription_handle") if isinstance(payload, dict) else None
        if not isinstance(handle, str):
            raise RuntimeError("push relay returned an invalid subscription handle")
        opaque_handle = handle.strip()
        if not 16 <= len(opaque_handle) <= 512:
            raise RuntimeError("push relay returned an invalid subscription handle")
        if (
            hmac.compare_digest(opaque_handle, provider_token)
            or provider_token in opaque_handle
            or opaque_handle in provider_token
        ):
            raise RuntimeError(
                "push relay returned provider-token material instead of an opaque handle"
            )
        return opaque_handle
    finally:
        if owns_client:
            client.close()


def unregister_push_subscription(
    settings: NotificationSettings,
    *,
    opaque_handle: str,
    http_client: httpx.Client | None = None,
) -> None:
    """Best-effort provider-token deletion without exposing it to the server."""

    if settings.relay_mode == "disabled" or not settings.relay_url:
        return
    headers = {"Content-Type": "application/json"}
    if settings.relay_token:
        headers["Authorization"] = f"Bearer {settings.relay_token}"
    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=15, follow_redirects=False)
    try:
        response = client.post(
            settings.relay_url,
            headers=headers,
            json={
                "operation": "unregister",
                "subscription_handle": opaque_handle,
            },
        )
        response.raise_for_status()
    finally:
        if owns_client:
            client.close()


def _opaque_payload(alert: CaregiverAlert) -> dict[str, str]:
    return {
        "event_id": str(alert.id),
        "event_type": "caregiver_attention",
        "created_at": alert.created_at.astimezone(UTC).isoformat(),
    }


def _deliver_push(
    client: httpx.Client,
    settings: NotificationSettings,
    delivery: NotificationDelivery,
    alert: CaregiverAlert,
) -> None:
    if settings.relay_mode == "disabled" or not settings.relay_url:
        raise RuntimeError("push relay is not configured")
    headers = {"Content-Type": "application/json"}
    if settings.relay_token:
        headers["Authorization"] = f"Bearer {settings.relay_token}"
    # No profile, medication, timing, or household identifier leaves the home
    # server. The relay receives only an opaque wake event and device handle.
    response = client.post(
        settings.relay_url,
        headers=headers,
        json={
            "operation": "wake",
            "wake_event_id": str(alert.id),
            "subscription_handle": delivery.recipient_key,
        },
    )
    response.raise_for_status()


def _deliver_webhook(
    client: httpx.Client,
    settings: NotificationSettings,
    alert: CaregiverAlert,
) -> None:
    if not settings.webhook_enabled or not settings.webhook_url:
        raise RuntimeError("webhook is not configured")
    body = json.dumps(_opaque_payload(alert), separators=(",", ":"), sort_keys=True).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if settings.webhook_secret:
        digest = hmac.new(settings.webhook_secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        headers["X-DoseHearth-Signature-256"] = f"sha256={digest}"
    response = client.post(settings.webhook_url, headers=headers, content=body)
    response.raise_for_status()


def _deliver_smtp(
    settings: NotificationSettings,
    recipient: str,
    alert: CaregiverAlert,
) -> None:
    if not settings.smtp_enabled or not settings.smtp_host or not settings.smtp_from_address:
        raise RuntimeError("SMTP is not configured")
    message = EmailMessage()
    message["Subject"] = "DoseHearth caregiver attention needed"
    message["From"] = settings.smtp_from_address
    message["To"] = recipient
    message.set_content(
        "DoseHearth has an unresolved reminder that needs attention.\n\n"
        f"Opaque event ID: {alert.id}\n\n"
        "Open your authenticated DoseHearth app to view the details."
    )
    context = ssl.create_default_context()
    if settings.smtp_security == "tls":
        smtp: smtplib.SMTP = smtplib.SMTP_SSL(
            settings.smtp_host,
            settings.smtp_port,
            timeout=15,
            context=context,
        )
    else:
        smtp = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15)
    try:
        if settings.smtp_security == "starttls":
            smtp.starttls(context=context)
        if settings.smtp_username:
            smtp.login(settings.smtp_username, settings.smtp_password or "")
        smtp.send_message(message)
    finally:
        try:
            smtp.quit()
        except (OSError, smtplib.SMTPException):
            smtp.close()


def _error_text(error: Exception) -> str:
    text = str(error).strip().replace("\n", " ")
    return f"{type(error).__name__}: {text[:400]}"


def process_notification_deliveries(
    session: Session,
    *,
    household_id: UUID | None = None,
    now: datetime | None = None,
    limit: int = 100,
    http_client: httpx.Client | None = None,
) -> DeliveryRunResult:
    moment = now or datetime.now(UTC)
    statement = select(NotificationDelivery).where(
        NotificationDelivery.status == "pending",
        NotificationDelivery.next_attempt_at <= moment,
    )
    if household_id is not None:
        statement = statement.where(NotificationDelivery.household_id == household_id)
    deliveries = list(
        session.scalars(
            statement.order_by(NotificationDelivery.next_attempt_at, NotificationDelivery.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    )
    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=15, follow_redirects=False)
    delivered = failed = cancelled = 0
    try:
        for delivery in deliveries:
            alert = session.get(CaregiverAlert, delivery.alert_id)
            settings = session.get(NotificationSettings, delivery.household_id)
            if alert is None or alert.status != "open":
                delivery.status = "cancelled"
                delivery.last_error = "alert no longer open"
                cancelled += 1
                continue
            if settings is None:
                error: Exception | None = RuntimeError("notification settings are missing")
            elif (
                delivery.channel == "smtp"
                and delivery.recipient_key not in settings.smtp_recipients
            ):
                delivery.status = "cancelled"
                delivery.last_error = "recipient is no longer configured"
                cancelled += 1
                continue
            else:
                error = None
                try:
                    if delivery.channel == "push":
                        _deliver_push(client, settings, delivery, alert)
                    elif delivery.channel == "smtp":
                        _deliver_smtp(settings, delivery.recipient_key, alert)
                    elif delivery.channel == "webhook":
                        _deliver_webhook(client, settings, alert)
                    else:
                        raise RuntimeError("unsupported delivery channel")
                except Exception as caught:  # adapters normalize below
                    error = caught

            delivery.attempts += 1
            if error is None:
                delivery.status = "delivered"
                delivery.delivered_at = moment
                delivery.last_error = None
                delivered += 1
            else:
                delivery.last_error = _error_text(error)
                if delivery.attempts >= MAX_ATTEMPTS:
                    delivery.status = "failed"
                else:
                    delay_minutes = min(60, 2 ** (delivery.attempts - 1))
                    delivery.next_attempt_at = moment + timedelta(minutes=delay_minutes)
                failed += 1
        session.flush()
    finally:
        if owns_client:
            client.close()
    return DeliveryRunResult(
        attempted=len(deliveries),
        delivered=delivered,
        failed=failed,
        cancelled=cancelled,
    )
