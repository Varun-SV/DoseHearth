"""Retryable outbound delivery for opaque push, SMTP, and webhooks.

Delivery runs in three phases with a committed transaction boundary between
them. The reason is that a household server has exactly one write lane: on
SQLite there is a single writer, and on PostgreSQL ``advance_reminders`` holds
``FOR UPDATE`` locks on every regimen in the household. An unreachable relay,
webhook, or SMTP host blocks for its full timeout, and a run of 100 deliveries
can therefore block for many minutes. Holding a write transaction open across
that wait stalls ``record_dose`` for concurrent callers, so the phases are:

1. Claim the due deliveries, resolve every cancellation, burn the attempt, and
   take a short lease — all in one short transaction, which is then committed.
2. Perform the network calls with **no transaction open** and no ORM object in
   reach, working only from the plain-data snapshots taken in phase 1.
3. Record each outcome in its own short transaction.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import smtplib
import ssl
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from urllib.parse import urlsplit, urlunsplit

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth.db import session_scope
from dosehearth.models import (
    CaregiverAlert,
    NotificationDelivery,
    NotificationSettings,
    PushSubscription,
)
from dosehearth.tenancy import deployment_mode
from dosehearth.url_validation import resolve_pinned_address

MAX_ATTEMPTS = 5

# How long a claimed delivery is held before another run may pick it up. It
# only has to outlast one attempt's network timeouts (15s for HTTP, 15s for
# SMTP); it exists so a process that dies mid-attempt releases the delivery
# instead of stranding it as permanently claimed.
CLAIM_LEASE = timedelta(minutes=5)

SessionScope = Callable[[], AbstractContextManager[Session]]


def _pinned_request(
    client: httpx.Client,
    method: str,
    url: str,
    **kwargs,
) -> httpx.Response:
    """Connect to the address just validated while retaining the real host."""

    parsed = urlsplit(url)
    hostname = parsed.hostname
    if not hostname:
        raise ValueError("request URL has no host")
    default_port = 443 if parsed.scheme == "https" else 80
    port = parsed.port or default_port
    address = resolve_pinned_address(hostname, port)
    literal = f"[{address}]" if ":" in address else address
    pinned_url = urlunsplit(
        (parsed.scheme, f"{literal}:{port}", parsed.path, parsed.query, parsed.fragment)
    )

    headers = httpx.Headers(kwargs.pop("headers", None))
    headers.setdefault("Host", hostname if port == default_port else f"{hostname}:{port}")
    extensions = dict(kwargs.pop("extensions", None) or {})
    if parsed.scheme == "https":
        extensions["sni_hostname"] = hostname
    return client.request(method, pinned_url, headers=headers, extensions=extensions, **kwargs)


def _connect_pinned_smtp(smtp: smtplib.SMTP, hostname: str, port: int) -> None:
    """Pin the socket address while TLS still verifies the configured host."""

    address = resolve_pinned_address(hostname, port)
    smtp._host = hostname
    code, message = smtp.connect(address, port)
    if code != 220:
        raise smtplib.SMTPConnectError(code, message)


def _relay_request(
    client: httpx.Client,
    method: str,
    url: str,
    **kwargs,
) -> httpx.Response:
    """Pin tenant-controlled relay requests in shared deployments."""

    if deployment_mode() == "multi_household":
        return _pinned_request(client, method, url, **kwargs)
    return client.request(method, url, **kwargs)


@dataclass(frozen=True, slots=True)
class DeliveryRunResult:
    attempted: int
    delivered: int
    failed: int
    cancelled: int


@dataclass(frozen=True, slots=True)
class _AlertSnapshot:
    """The alert fields an outbound payload needs, copied out of the session."""

    id: uuid.UUID
    created_at: datetime


@dataclass(frozen=True, slots=True)
class _SettingsSnapshot:
    """The household's adapter configuration, copied out of the session."""

    relay_mode: str
    relay_url: str | None
    relay_token: str | None
    smtp_enabled: bool
    smtp_host: str | None
    smtp_port: int
    smtp_security: str
    smtp_username: str | None
    smtp_password: str | None
    smtp_from_address: str | None
    webhook_enabled: bool
    webhook_url: str | None
    webhook_secret: str | None

    @classmethod
    def of(cls, settings: NotificationSettings) -> _SettingsSnapshot:
        return cls(
            relay_mode=settings.relay_mode,
            relay_url=settings.relay_url,
            relay_token=settings.relay_token,
            smtp_enabled=settings.smtp_enabled,
            smtp_host=settings.smtp_host,
            smtp_port=settings.smtp_port,
            smtp_security=settings.smtp_security,
            smtp_username=settings.smtp_username,
            smtp_password=settings.smtp_password,
            smtp_from_address=settings.smtp_from_address,
            webhook_enabled=settings.webhook_enabled,
            webhook_url=settings.webhook_url,
            webhook_secret=settings.webhook_secret,
        )


@dataclass(frozen=True, slots=True)
class _DeliveryPlan:
    """Everything one outbound attempt needs, with no database handle.

    Phase 2 runs outside any transaction, so it must not reach an ORM object:
    a lazy attribute load there would open a transaction and hold it for the
    length of the network call, which is exactly what this split prevents.
    """

    delivery_id: uuid.UUID
    channel: str
    recipient_key: str
    alert: _AlertSnapshot
    settings: _SettingsSnapshot | None
    # The attempt number this claim burned. It advances by exactly one per
    # claim, so it doubles as an ownership token: a worker may only record an
    # outcome while the row still reads the attempt it claimed.
    attempts: int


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
        response = _relay_request(
            client,
            "POST",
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
        response = _relay_request(
            client,
            "POST",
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


def _opaque_payload(alert: _AlertSnapshot) -> dict[str, str]:
    return {
        "event_id": str(alert.id),
        "event_type": "caregiver_attention",
        "created_at": alert.created_at.astimezone(UTC).isoformat(),
    }


def _deliver_push(
    client: httpx.Client,
    settings: _SettingsSnapshot,
    recipient_key: str,
    alert: _AlertSnapshot,
) -> None:
    if settings.relay_mode == "disabled" or not settings.relay_url:
        raise RuntimeError("push relay is not configured")
    headers = {"Content-Type": "application/json"}
    if settings.relay_token:
        headers["Authorization"] = f"Bearer {settings.relay_token}"
    # No profile, medication, timing, or household identifier leaves the home
    # server. The relay receives only an opaque wake event and device handle.
    response = _relay_request(
        client,
        "POST",
        settings.relay_url,
        headers=headers,
        json={
            "operation": "wake",
            "wake_event_id": str(alert.id),
            "subscription_handle": recipient_key,
        },
    )
    response.raise_for_status()


def _deliver_webhook(
    client: httpx.Client,
    settings: _SettingsSnapshot,
    alert: _AlertSnapshot,
) -> None:
    if not settings.webhook_enabled or not settings.webhook_url:
        raise RuntimeError("webhook is not configured")
    body = json.dumps(
        _opaque_payload(alert), separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if settings.webhook_secret:
        digest = hmac.new(
            settings.webhook_secret.encode("utf-8"), body, hashlib.sha256
        ).hexdigest()
        headers["X-DoseHearth-Signature-256"] = f"sha256={digest}"
    response = _pinned_request(
        client,
        "POST",
        settings.webhook_url,
        headers=headers,
        content=body,
    )
    response.raise_for_status()


def _deliver_smtp(
    settings: _SettingsSnapshot,
    recipient: str,
    alert: _AlertSnapshot,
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
        smtp: smtplib.SMTP = smtplib.SMTP_SSL(timeout=15, context=context)
    else:
        smtp = smtplib.SMTP(timeout=15)
    try:
        if deployment_mode() == "multi_household":
            _connect_pinned_smtp(smtp, settings.smtp_host, settings.smtp_port)
        else:
            smtp._host = settings.smtp_host
            code, banner = smtp.connect(settings.smtp_host, settings.smtp_port)
            if code != 220:
                raise smtplib.SMTPConnectError(code, banner)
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


def _push_recipient_is_current(
    session: Session, delivery: NotificationDelivery, alert: CaregiverAlert, moment: datetime
) -> bool:
    subscription = session.scalar(
        select(PushSubscription).where(
            PushSubscription.household_id == delivery.household_id,
            PushSubscription.opaque_handle == delivery.recipient_key,
            PushSubscription.enabled.is_(True),
        )
    )
    if subscription is None:
        return False
    from dosehearth.services import _subscription_can_receive

    return _subscription_can_receive(session, subscription, alert, moment)


def _disable_expired_session_subscriptions(
    session: Session, moment: datetime
) -> list[tuple[_SettingsSnapshot, str]]:
    """Disable expired local grants and return relay handles to retire post-commit."""

    from dosehearth.services import _subscription_session_is_usable

    to_unregister: list[tuple[_SettingsSnapshot, str]] = []
    settings_by_household: dict[uuid.UUID, NotificationSettings | None] = {}
    for subscription in session.scalars(
        select(PushSubscription).where(PushSubscription.enabled.is_(True))
    ):
        if not _subscription_session_is_usable(session, subscription, moment):
            if subscription.household_id not in settings_by_household:
                settings_by_household[subscription.household_id] = session.get(
                    NotificationSettings, subscription.household_id
                )
            settings = settings_by_household[subscription.household_id]
            if settings is not None:
                to_unregister.append(
                    (_SettingsSnapshot.of(settings), subscription.opaque_handle)
                )
            subscription.enabled = False
            subscription.updated_at = moment
    return to_unregister


def _claim_next_delivery(
    session: Session, moment: datetime, *, skip: set[uuid.UUID]
) -> tuple[_DeliveryPlan | None, int, int]:
    """Phase 1: claim exactly one delivery, settling anything ahead of it.

    One row per transaction, not a batch. A lease has to outlive the attempt
    it protects, and a batch of up to ``limit`` sequential attempts at a 15s
    timeout each runs far past any lease short enough to be useful for
    recovering a crashed worker's rows. Claiming one at a time makes the lease
    cover exactly one network call, which is a bound that actually holds.

    Cancellations and rows already past the retry ceiling are settled here,
    inside this transaction, so they cost no network call and cannot be
    claimed again.
    """

    cancelled = 0
    exhausted = 0
    statement = (
        select(NotificationDelivery)
        .where(
            NotificationDelivery.status == "pending",
            NotificationDelivery.next_attempt_at <= moment,
        )
        .order_by(NotificationDelivery.next_attempt_at, NotificationDelivery.id)
        .with_for_update(skip_locked=True)
    )
    if skip:
        statement = statement.where(NotificationDelivery.id.not_in(skip))
    for delivery in session.scalars(statement):
        alert = session.get(CaregiverAlert, delivery.alert_id)
        settings = session.get(NotificationSettings, delivery.household_id)
        if alert is None or alert.status != "open":
            delivery.status = "cancelled"
            delivery.last_error = "alert no longer open"
            cancelled += 1
            continue
        if delivery.channel == "push" and not _push_recipient_is_current(
            session, delivery, alert, moment
        ):
            delivery.status = "cancelled"
            delivery.last_error = "push recipient is no longer authorized"
            cancelled += 1
            continue
        if settings is not None and delivery.recipient_key != "configuration-missing" and (
            (delivery.channel == "webhook" and (
                not settings.webhook_enabled or delivery.recipient_key != settings.webhook_url
            )) or (delivery.channel == "smtp" and (
                not settings.smtp_enabled
                or delivery.recipient_key not in settings.smtp_recipients
            ))
        ):
            delivery.status = "cancelled"
            delivery.last_error = "delivery destination is no longer configured"
            cancelled += 1
            continue
        if delivery.attempts >= MAX_ATTEMPTS:
            # The ceiling is enforced here as well as on the outcome, because
            # a worker that died mid-attempt leaves the row pending with its
            # attempt already burned. Without this it would be claimed again
            # and contact the recipient a sixth, seventh, nth time -- the
            # ceiling would bound recorded outcomes but not actual sends.
            delivery.status = "failed"
            if not delivery.last_error:
                delivery.last_error = "retry ceiling reached without a recorded outcome"
            exhausted += 1
            continue
        delivery.attempts += 1
        delivery.next_attempt_at = moment + CLAIM_LEASE
        plan = _DeliveryPlan(
            delivery_id=delivery.id,
            channel=delivery.channel,
            recipient_key=delivery.recipient_key,
            alert=_AlertSnapshot(id=alert.id, created_at=alert.created_at),
            settings=_SettingsSnapshot.of(settings) if settings is not None else None,
            attempts=delivery.attempts,
        )
        session.flush()
        return plan, cancelled, exhausted
    session.flush()
    return None, cancelled, exhausted


def _attempt_delivery(client: httpx.Client, plan: _DeliveryPlan) -> Exception | None:
    """Phase 2: the network call. Must not touch the database."""

    if plan.settings is None:
        return RuntimeError("notification settings are missing")
    try:
        if plan.channel == "push":
            _deliver_push(client, plan.settings, plan.recipient_key, plan.alert)
        elif plan.channel == "smtp":
            _deliver_smtp(plan.settings, plan.recipient_key, plan.alert)
        elif plan.channel == "webhook":
            _deliver_webhook(client, plan.settings, plan.alert)
        else:
            raise RuntimeError("unsupported delivery channel")
    except Exception as caught:  # adapters normalize below
        return caught
    return None


def record_delivery_outcome(
    session: Session, plan: _DeliveryPlan, moment: datetime, error: Exception | None
) -> bool:
    """Phase 3: write one attempt's result in its own short transaction.

    Returns False when this worker no longer owns the row, having written
    nothing.
    """

    delivery = session.get(NotificationDelivery, plan.delivery_id, with_for_update=True)
    if delivery is None or delivery.status != "pending":
        # Cancelled or resolved by someone else while the attempt was in
        # flight. The attempt already happened; do not revive the row.
        return False
    if delivery.attempts != plan.attempts:
        # The fence. This worker's lease lapsed and another claimed the row,
        # advancing the attempt; that newer attempt owns the outcome now.
        # Writing ours would stamp a stale result over a fresher one -- and if
        # ours said "delivered", it would retire a row whose live attempt is
        # still in flight.
        return False
    if error is None:
        delivery.status = "delivered"
        delivery.delivered_at = moment
        delivery.last_error = None
    else:
        delivery.last_error = _error_text(error)
        if delivery.attempts >= MAX_ATTEMPTS:
            delivery.status = "failed"
        else:
            delay_minutes = min(60, 2 ** (delivery.attempts - 1))
            delivery.next_attempt_at = moment + timedelta(minutes=delay_minutes)
    session.flush()
    return True


def process_notification_deliveries(
    *,
    session_factory: SessionScope | None = None,
    now: datetime | None = None,
    limit: int = 100,
    http_client: httpx.Client | None = None,
) -> DeliveryRunResult:
    """Deliver queued caregiver notifications without holding a write lock.

    This manages its own transactions rather than joining a caller's, because
    the boundary between claiming and sending is the point of the exercise.
    """

    scope = session_factory or session_scope
    moment = now or datetime.now(UTC)
    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=15, follow_redirects=False)
    delivered = failed = cancelled = exhausted = 0
    sent = 0
    # Rows this run has already attempted. Their own status and backoff keep
    # them out of the next claim anyway; this makes that independent of the
    # clock the caller pinned.
    handled: set[uuid.UUID] = set()
    try:
        # Local authorization changes commit before relay cleanup starts. The
        # old handle is unusable from this point even if the relay is offline,
        # and no database write lock is held across the network request.
        with scope() as session:
            expired_handles = _disable_expired_session_subscriptions(session, moment)
        for settings, opaque_handle in expired_handles:
            with suppress(Exception):
                unregister_push_subscription(
                    settings,
                    opaque_handle=opaque_handle,
                    http_client=client,
                )

        while sent < limit:
            # Claim, send, record -- one row at a time, each database step in
            # its own committed transaction. No lock is held across the
            # network call, and the lease covers exactly one attempt.
            with scope() as session:
                plan, run_cancelled, run_exhausted = _claim_next_delivery(
                    session, moment, skip=handled
                )
            cancelled += run_cancelled
            exhausted += run_exhausted
            if plan is None:
                break
            handled.add(plan.delivery_id)
            sent += 1
            error = _attempt_delivery(client, plan)
            # A caller that pinned ``now`` wants a deterministic clock. Otherwise
            # the backoff is measured from when this attempt actually finished,
            # so a slow run does not schedule retries that are already overdue.
            outcome_at = moment if now is not None else datetime.now(UTC)
            with scope() as session:
                recorded = record_delivery_outcome(session, plan, outcome_at, error)
            if not recorded:
                # Fenced out: the row moved on without us. Neither outcome is
                # this run's to report.
                continue
            if error is None:
                delivered += 1
            else:
                failed += 1
    finally:
        if owns_client:
            client.close()
    return DeliveryRunResult(
        attempted=sent + cancelled + exhausted,
        delivered=delivered,
        # A row retired at the ceiling without a live attempt is a failure of
        # the delivery, even though this run never contacted the recipient.
        failed=failed + exhausted,
        cancelled=cancelled,
    )
