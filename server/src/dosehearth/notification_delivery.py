"""Retryable outbound delivery for opaque push, SMTP, and webhooks."""

from __future__ import annotations

import hashlib
import hmac
import json
import smtplib
import ssl
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth.models import (
    CaregiverAlert,
    NotificationDelivery,
    NotificationSettings,
    PushSubscription,
)
from dosehearth.tenancy import deployment_mode
from dosehearth.url_validation import resolve_pinned_address

MAX_ATTEMPTS = 5


def _pinned_request(
    client: httpx.Client,
    method: str,
    url: str,
    **kwargs,
) -> httpx.Response:
    """Send a request to ``url`` pinned to its already-validated address.

    Rewrites the request to connect to the literal IP ``resolve_pinned_address``
    just resolved and checked, rather than letting the transport resolve the
    hostname again at connect time -- a second, independent resolution could
    return a different (and unsafe) address than the one just validated,
    which is exactly the DNS-rebinding gap this closes. The ``Host`` header
    and, for HTTPS, TLS's SNI/certificate-hostname check are both still
    pinned to the real hostname via the ``sni_hostname`` extension, so this
    is transparent to the destination and to certificate verification.
    """

    parsed = urlsplit(url)
    hostname = parsed.hostname
    if not hostname:
        raise ValueError("request URL has no host")
    default_port = 443 if parsed.scheme == "https" else 80
    port = parsed.port or default_port
    address = resolve_pinned_address(hostname, port)
    literal = f"[{address}]" if ":" in address else address
    netloc = f"{literal}:{port}"
    pinned_url = urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))

    headers = httpx.Headers(kwargs.pop("headers", None))
    headers.setdefault("Host", hostname if port == default_port else f"{hostname}:{port}")
    extensions = dict(kwargs.pop("extensions", None) or {})
    if parsed.scheme == "https":
        extensions["sni_hostname"] = hostname
    return client.request(method, pinned_url, headers=headers, extensions=extensions, **kwargs)


def _connect_pinned_smtp(smtp: smtplib.SMTP, hostname: str, port: int) -> None:
    """Connect ``smtp`` to ``hostname``'s already-validated, pinned address.

    ``smtplib`` has no public API for "connect to this address but verify
    TLS against that hostname" the way httpx's ``sni_hostname`` extension
    does. Its ``connect()`` never touches ``self._host`` (only ``__init__``
    does), and both ``SMTP.starttls()`` and ``SMTP_SSL._get_socket()`` use
    ``self._host`` -- not the address just connected to -- as the TLS
    ``server_hostname``. So constructing the client without a host (which
    skips its auto-connect), setting ``_host`` to the real hostname
    ourselves, and then connecting to the pinned address gets the same
    pinned-connect/real-hostname-verify split httpx gives natively: the
    resolution that was just validated is the one actually connected to,
    and the certificate is still checked against the real name.
    """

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
    """Send a push-relay request, pinned only in multi-household mode.

    A single-household relay is the household's own choice of
    infrastructure and may legitimately live on the household's own
    network, so it is left unrestricted there, same as before. In
    multi-household mode ``relay_url`` is tenant-controlled but the
    network it can reach is the shared server's, not necessarily the
    tenant's own -- so it gets the same DNS-rebinding-safe pinning
    webhooks always get, regardless of deployment mode.
    """

    if deployment_mode() == "multi_household":
        return _pinned_request(client, method, url, **kwargs)
    return client.request(method, url, **kwargs)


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
    response = _relay_request(
        client,
        "POST",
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
    response = _pinned_request(client, "POST", settings.webhook_url, headers=headers, content=body)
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
        smtp: smtplib.SMTP = smtplib.SMTP_SSL(timeout=15, context=context)
    else:
        smtp = smtplib.SMTP(timeout=15)
    try:
        # A single-household SMTP host is the household's own choice of
        # infrastructure (self-hosted mail server, LAN relay) and is
        # connected to normally, exactly as before. In multi-household mode
        # smtp_host is tenant-controlled but the network it can reach is
        # the shared server's, not necessarily the tenant's own, so it gets
        # the same DNS-rebinding-safe pinned connect as relay_url/webhook_url.
        if deployment_mode() == "multi_household":
            _connect_pinned_smtp(smtp, settings.smtp_host, settings.smtp_port)
        else:
            # connect() does not set the hostname used by SSL/STARTTLS.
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
    session: Session,
    moment: datetime,
    household_id: UUID | None,
) -> None:
    """Retire relay handles whose creating login can no longer authorize wakes."""

    statement = select(PushSubscription).where(PushSubscription.enabled.is_(True))
    if household_id is not None:
        statement = statement.where(PushSubscription.household_id == household_id)
    from dosehearth.services import _subscription_session_is_usable

    settings_by_household: dict[UUID, NotificationSettings | None] = {}
    for subscription in session.scalars(statement):
        if _subscription_session_is_usable(session, subscription, moment):
            continue
        if subscription.household_id not in settings_by_household:
            settings_by_household[subscription.household_id] = session.get(
                NotificationSettings,
                subscription.household_id,
            )
        settings = settings_by_household[subscription.household_id]
        if settings is not None:
            # Local authority ends even if the relay is temporarily
            # unreachable; its encrypted handle is still retention-bound.
            with suppress(Exception):
                unregister_push_subscription(
                    settings,
                    opaque_handle=subscription.opaque_handle,
                )
        subscription.enabled = False
        subscription.updated_at = moment


def process_notification_deliveries(
    session: Session,
    *,
    household_id: UUID | None = None,
    now: datetime | None = None,
    limit: int = 100,
    http_client: httpx.Client | None = None,
) -> DeliveryRunResult:
    moment = now or datetime.now(UTC)
    _disable_expired_session_subscriptions(session, moment, household_id)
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
    owns_client = False
    client = http_client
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
            if delivery.channel == "push" and not _push_recipient_is_current(
                session, delivery, alert, moment
            ):
                delivery.status = "cancelled"
                delivery.last_error = "push recipient is no longer authorized"
                cancelled += 1
                continue
            if (
                settings is not None
                and delivery.recipient_key != "configuration-missing"
                and (
                    (
                        delivery.channel == "webhook"
                        and (
                            not settings.webhook_enabled
                            or delivery.recipient_key != settings.webhook_url
                        )
                    )
                    or (
                        delivery.channel == "smtp"
                        and (
                            not settings.smtp_enabled
                            or delivery.recipient_key not in settings.smtp_recipients
                        )
                    )
                )
            ):
                delivery.status = "cancelled"
                delivery.last_error = "delivery destination is no longer configured"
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
                        if client is None:
                            client = httpx.Client(timeout=15, follow_redirects=False)
                            owns_client = True
                        _deliver_push(client, settings, delivery, alert)
                    elif delivery.channel == "smtp":
                        _deliver_smtp(settings, delivery.recipient_key, alert)
                    elif delivery.channel == "webhook":
                        if client is None:
                            client = httpx.Client(timeout=15, follow_redirects=False)
                            owns_client = True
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
        if owns_client and client is not None:
            client.close()
    return DeliveryRunResult(
        attempted=len(deliveries),
        delivered=delivered,
        failed=failed,
        cancelled=cancelled,
    )
