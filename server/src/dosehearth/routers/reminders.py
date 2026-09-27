"""Reminder interactions, caregiver Attention inbox, and delivery settings."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from dosehearth.access import (
    accessible_profile_ids_for_capability,
    require_profile_capability,
    require_regimen_access,
)
from dosehearth.auth import CurrentPrincipal, RequireCaregiver, RequireManager
from dosehearth.db import get_db
from dosehearth.models import (
    CaregiverAlert,
    Household,
    NotificationDelivery,
    NotificationSettings,
    PushSubscription,
    ReminderState,
)
from dosehearth.notification_delivery import (
    register_push_provider_token,
    unregister_push_subscription,
)
from dosehearth.schemas import (
    CaregiverAlertResponse,
    NotificationDeliveryResponse,
    NotificationSettingsResponse,
    NotificationSettingsUpdate,
    PushRegistrationStatus,
    PushSubscriptionRegister,
    PushSubscriptionResponse,
    ReminderAdvanceResponse,
    ReminderInteractionCreate,
    ReminderInteractionResponse,
)
from dosehearth.services import (
    ServiceError,
    advance_reminders,
    record_audit,
    record_reminder_interaction,
)
from dosehearth.tenancy import deployment_mode
from dosehearth.url_validation import normalize_http_url, unsafe_tenant_host_reason

router = APIRouter(prefix="/api/v1/reminders", tags=["reminders and escalation"])

# Registration bounds. A real installation registers once, and again only when
# the platform rotates its provider token, so these are far above normal use
# while still keeping one account from spending the household's shared relay
# budget in a loop.
PUSH_REGISTRATION_MIN_INTERVAL = timedelta(seconds=30)
PUSH_REGISTRATION_WINDOW = timedelta(minutes=10)
PUSH_REGISTRATION_WINDOW_LIMIT = 20


@router.post(
    "/interactions",
    response_model=ReminderInteractionResponse,
    status_code=status.HTTP_201_CREATED,
)
def log_interaction(
    payload: ReminderInteractionCreate,
    principal: RequireCaregiver,
    session: Session = Depends(get_db),
) -> ReminderInteractionResponse:
    regimen = require_regimen_access(session, principal, payload.regimen_id)
    require_profile_capability(
        session,
        principal,
        regimen.profile_id,
        action="log_dose",
        category="doses",
    )
    try:
        recorded = record_reminder_interaction(
            session,
            household_id=principal.household_id,
            actor_account_id=principal.account_id,
            regimen=regimen,
            occurrence_id=payload.occurrence_id,
            scheduled_at=payload.scheduled_at,
            expected_revision=payload.expected_revision,
            interaction=payload.interaction,
            snooze_until=payload.snooze_until,
            occurred_at=payload.occurred_at,
            device_id=payload.device_id,
            device_sequence=payload.device_sequence,
            event_id=payload.event_id,
        )
    except ServiceError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    row = recorded.interaction
    state_row = recorded.state
    return ReminderInteractionResponse(
        id=row.id,
        regimen_id=row.regimen_id,
        profile_id=row.profile_id,
        occurrence_id=row.occurrence_id,
        scheduled_at=row.scheduled_at,
        interaction=row.interaction,
        snooze_until=row.snooze_until,
        occurred_at=row.occurred_at,
        recorded_at=row.recorded_at,
        state_status=state_row.status,
        revision=state_row.revision,
        re_alert_count=state_row.re_alert_count,
        next_alert_at=state_row.next_alert_at,
        duplicate=recorded.duplicate,
    )


def _alert_response(alert: CaregiverAlert) -> CaregiverAlertResponse:
    return CaregiverAlertResponse(
        id=alert.id,
        occurrence_id=alert.occurrence_id,
        regimen_id=alert.regimen_id,
        profile_id=alert.profile_id,
        profile_name=alert.profile.display_name,
        medication_wording=alert.regimen.medication.exact_wording,
        scheduled_at=alert.scheduled_at,
        status=alert.status,
        reason=alert.reason,
        acknowledged_by=alert.acknowledged_by,
        acknowledged_at=alert.acknowledged_at,
        resolved_at=alert.resolved_at,
        created_at=alert.created_at,
        updated_at=alert.updated_at,
    )


@router.get("/inbox", response_model=list[CaregiverAlertResponse])
def caregiver_inbox(
    principal: RequireCaregiver,
    include_resolved: bool = False,
    limit: int = Query(default=100, ge=1, le=500),
    session: Session = Depends(get_db),
) -> list[CaregiverAlertResponse]:
    statement = select(CaregiverAlert).where(CaregiverAlert.household_id == principal.household_id)
    scope = accessible_profile_ids_for_capability(
        session,
        principal,
        action="view_attention",
        category="doses",
    )
    if scope is not None:
        if not scope:
            return []
        statement = statement.where(CaregiverAlert.profile_id.in_(scope))
    if not include_resolved:
        statement = statement.where(CaregiverAlert.status != "resolved")
    alerts = session.scalars(statement.order_by(CaregiverAlert.updated_at.desc()).limit(limit))
    return [_alert_response(item) for item in alerts]


@router.post(
    "/inbox/{alert_id}/acknowledge",
    response_model=CaregiverAlertResponse,
)
def acknowledge_alert(
    alert_id: UUID,
    principal: RequireCaregiver,
    session: Session = Depends(get_db),
) -> CaregiverAlertResponse:
    # Read the alert first to discover the paired reminder, then acquire the
    # reminder lock before the alert lock. Dose resolution takes the same
    # ReminderState -> CaregiverAlert order; matching it prevents a PostgreSQL
    # deadlock when acknowledgement races with a dose.
    alert = session.scalar(
        select(CaregiverAlert).where(
            CaregiverAlert.id == alert_id,
            CaregiverAlert.household_id == principal.household_id,
        )
    )
    if alert is None:
        raise HTTPException(status_code=404, detail="caregiver alert not found")
    require_profile_capability(
        session,
        principal,
        alert.profile_id,
        action="acknowledge_attention",
        category="doses",
    )
    reminder = session.scalar(
        select(ReminderState)
        .where(
            ReminderState.household_id == principal.household_id,
            ReminderState.occurrence_id == alert.occurrence_id,
        )
        .with_for_update()
    )
    alert = session.scalar(
        select(CaregiverAlert)
        .where(
            CaregiverAlert.id == alert_id,
            CaregiverAlert.household_id == principal.household_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if alert is None:
        raise HTTPException(status_code=404, detail="caregiver alert not found")
    require_profile_capability(
        session,
        principal,
        alert.profile_id,
        action="acknowledge_attention",
        category="doses",
    )
    if alert.status == "resolved":
        raise HTTPException(status_code=409, detail="caregiver alert is already resolved")
    moment = datetime.now(UTC)
    if alert.status == "open":
        alert.status = "acknowledged"
        alert.acknowledged_by = principal.account_id
        alert.acknowledged_at = moment
        alert.updated_at = moment
        if reminder is not None and reminder.status != "resolved":
            reminder.status = "acknowledged"
            reminder.revision += 1
            reminder.next_alert_at = None
            reminder.snoozed_until = None
            reminder.updated_at = moment
        record_audit(
            session,
            principal.household_id,
            principal.account_id,
            "reminder.escalation_acknowledged",
            "caregiver_alert",
            alert.id,
            {"occurrence_id": str(alert.occurrence_id)},
        )
        session.flush()
    return _alert_response(alert)


@router.post("/advance", response_model=ReminderAdvanceResponse)
def advance(
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> ReminderAdvanceResponse:
    result = advance_reminders(session, principal.household_id)
    return ReminderAdvanceResponse(
        scanned_occurrences=result.scanned_occurrences,
        alerts_created=result.alerts_created,
        alerts_resolved=result.alerts_resolved,
        deliveries_queued=result.deliveries_queued,
    )


@router.get("/push-registration", response_model=PushRegistrationStatus)
def push_registration_status(
    principal: RequireCaregiver,
    device_id: UUID = Query(...),
    session: Session = Depends(get_db),
) -> PushRegistrationStatus:
    settings = session.get(NotificationSettings, principal.household_id)
    mode = settings.relay_mode if settings is not None else "disabled"
    enabled = bool(settings and mode != "disabled" and settings.relay_url)
    subscription = session.scalar(
        select(PushSubscription.id).where(
            PushSubscription.household_id == principal.household_id,
            PushSubscription.account_id == principal.account_id,
            PushSubscription.device_id == device_id,
            PushSubscription.auth_session_id == principal.session_id,
            PushSubscription.enabled.is_(True),
        )
    )
    return PushRegistrationStatus(
        enabled=enabled,
        relay_mode=mode,
        registration_required=enabled and subscription is None,
    )


@router.post(
    "/push-subscriptions/register",
    response_model=PushSubscriptionResponse,
)
def register_push_subscription(
    payload: PushSubscriptionRegister,
    principal: RequireCaregiver,
    session: Session = Depends(get_db),
) -> PushSubscription:
    settings = session.get(NotificationSettings, principal.household_id)
    if settings is None or settings.relay_mode == "disabled" or not settings.relay_url:
        raise HTTPException(status_code=409, detail="push relay is not configured")

    # A wake is only ever delivered to a manager, or to a caregiver holding a
    # current view_attention + doses grant -- see _subscription_can_receive()
    # in services.py, which applies exactly this test at delivery time. An
    # account without one can never receive anything it registers for, yet
    # every registration still forwards a provider token to the shared relay
    # and spends the household's per-client request budget there, which
    # legitimate wakes need. Refuse up front rather than registering a
    # subscription that delivery will always skip.
    attention_profiles = accessible_profile_ids_for_capability(
        session, principal, action="view_attention", category="doses"
    )
    if attention_profiles is not None and not attention_profiles:
        raise HTTPException(
            status_code=403,
            detail="push registration requires an attention capability on at least one profile",
        )

    now = datetime.now(UTC)
    row = session.scalar(
        select(PushSubscription).where(
            PushSubscription.household_id == principal.household_id,
            PushSubscription.account_id == principal.account_id,
            PushSubscription.device_id == payload.device_id,
        )
    )
    # Bound how much relay budget one account can spend. The per-device
    # minimum interval stops a client retry loop from re-registering the same
    # installation continuously; the per-account window bounds the same abuse
    # spread across freshly-invented device ids. Both are far above what a
    # real installation needs -- a device registers once and again only when
    # the platform rotates its provider token.
    if (
        row is not None
        and row.auth_session_id == principal.session_id
        and row.updated_at > now - PUSH_REGISTRATION_MIN_INTERVAL
    ):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="this device registered for push too recently; try again shortly",
            headers={"Retry-After": str(int(PUSH_REGISTRATION_MIN_INTERVAL.total_seconds()))},
        )
    recent_registrations = (
        session.scalar(
            select(func.count())
            .select_from(PushSubscription)
            .where(
                PushSubscription.household_id == principal.household_id,
                PushSubscription.account_id == principal.account_id,
                PushSubscription.updated_at > now - PUSH_REGISTRATION_WINDOW,
            )
        )
        or 0
    )
    if recent_registrations >= PUSH_REGISTRATION_WINDOW_LIMIT:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="too many push registrations; try again later",
            headers={"Retry-After": str(int(PUSH_REGISTRATION_WINDOW.total_seconds()))},
        )

    try:
        handle = register_push_provider_token(
            settings,
            platform=payload.platform,
            provider_token=payload.provider_token,
        )
    except Exception as error:
        raise HTTPException(
            status_code=502,
            detail="push relay registration failed",
        ) from error

    if row is None:
        row = PushSubscription(
            household_id=principal.household_id,
            account_id=principal.account_id,
            auth_session_id=principal.session_id,
            device_id=payload.device_id,
            platform=payload.platform,
            opaque_handle=handle,
        )
        session.add(row)
    else:
        previous_handle = row.opaque_handle
        row.platform = payload.platform
        row.opaque_handle = handle
        row.auth_session_id = principal.session_id
        row.enabled = True
        row.updated_at = now
        if previous_handle and previous_handle != handle:
            # The relay issues a new handle per registration, so a provider
            # token rotation leaves the previous handle live at the relay with
            # this device's old encrypted provider token still attached.
            # Overwriting the only local reference to it would strand that
            # material until the relay's own retention pruning removes it, and
            # a later disable would only retire the new handle. Retire it now,
            # best effort, on the same terms as disable_push_subscription.
            try:
                unregister_push_subscription(settings, opaque_handle=previous_handle)
            except Exception as error:
                record_audit(
                    session,
                    principal.household_id,
                    principal.account_id,
                    "notification.push_subscription_cleanup_deferred",
                    "push_subscription",
                    row.id,
                    {"error_type": type(error).__name__},
                    security_mandatory=True,
                )
    session.flush()
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "notification.push_subscription_registered",
        "push_subscription",
        row.id,
        {"device_id": str(payload.device_id), "platform": payload.platform},
    )
    return row


@router.delete("/push-subscriptions/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
def disable_push_subscription(
    device_id: UUID,
    principal: CurrentPrincipal,
    session: Session = Depends(get_db),
) -> None:
    row = session.scalar(
        select(PushSubscription).where(
            PushSubscription.household_id == principal.household_id,
            PushSubscription.account_id == principal.account_id,
            PushSubscription.device_id == device_id,
        )
    )
    if row is not None:
        settings = session.get(NotificationSettings, principal.household_id)
        if row.enabled and settings is not None:
            try:
                unregister_push_subscription(settings, opaque_handle=row.opaque_handle)
            except Exception as error:
                # The device loses local authority immediately even if the
                # relay is offline. Reference relays also prune inactive
                # handles; the audit trail records that prompt deletion was
                # deferred without persisting provider-token material.
                record_audit(
                    session,
                    principal.household_id,
                    principal.account_id,
                    "notification.push_subscription_cleanup_deferred",
                    "push_subscription",
                    row.id,
                    {"error_type": type(error).__name__},
                    security_mandatory=True,
                )
        row.enabled = False
        row.updated_at = datetime.now(UTC)
        record_audit(
            session,
            principal.household_id,
            principal.account_id,
            "notification.push_subscription_disabled",
            "push_subscription",
            row.id,
            {"device_id": str(device_id)},
        )


def _settings_response(row: NotificationSettings | None) -> NotificationSettingsResponse:
    if row is None:
        return NotificationSettingsResponse(
            relay_mode="disabled",
            relay_url=None,
            relay_token_configured=False,
            smtp_enabled=False,
            smtp_host=None,
            smtp_port=587,
            smtp_security="starttls",
            smtp_username=None,
            smtp_password_configured=False,
            smtp_from_address=None,
            smtp_recipients=[],
            webhook_enabled=False,
            webhook_url=None,
            webhook_secret_configured=False,
            updated_at=None,
        )
    return NotificationSettingsResponse(
        relay_mode=row.relay_mode,
        relay_url=row.relay_url,
        relay_token_configured=bool(row.relay_token),
        smtp_enabled=row.smtp_enabled,
        smtp_host=row.smtp_host,
        smtp_port=row.smtp_port,
        smtp_security=row.smtp_security,
        smtp_username=row.smtp_username,
        smtp_password_configured=bool(row.smtp_password),
        smtp_from_address=row.smtp_from_address,
        smtp_recipients=row.smtp_recipients,
        webhook_enabled=row.webhook_enabled,
        webhook_url=row.webhook_url,
        webhook_secret_configured=bool(row.webhook_secret),
        updated_at=row.updated_at,
    )


@router.get("/settings", response_model=NotificationSettingsResponse)
def get_notification_settings(
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> NotificationSettingsResponse:
    return _settings_response(session.get(NotificationSettings, principal.household_id))


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


@router.post("/settings", response_model=NotificationSettingsResponse)
def update_notification_settings(
    payload: NotificationSettingsUpdate,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> NotificationSettingsResponse:
    row = session.get(NotificationSettings, principal.household_id)
    if row is None:
        # SQLAlchemy column defaults run during INSERT, but this endpoint must
        # validate the in-memory object before it is flushed. Seed every
        # behavioral default explicitly so a safe partial update (for example,
        # configuring only a webhook) cannot treat ``None`` as an enabled
        # relay mode.
        row = NotificationSettings(
            household_id=principal.household_id,
            relay_mode="disabled",
            smtp_enabled=False,
            smtp_port=587,
            smtp_security="starttls",
            smtp_recipients=[],
            webhook_enabled=False,
        )
        session.add(row)
    fields = payload.model_fields_set
    previous_relay_mode = row.relay_mode
    previous_relay_url = row.relay_url
    previous_relay_token = row.relay_token
    previous_webhook_url = row.webhook_url
    previous_smtp_recipients = list(row.smtp_recipients)
    previous_webhook_url = row.webhook_url
    relay_token_replacement = _clean(payload.relay_token) if "relay_token" in fields else None
    smtp_password_replacement = _clean(payload.smtp_password) if "smtp_password" in fields else None
    webhook_secret_replacement = (
        _clean(payload.webhook_secret) if "webhook_secret" in fields else None
    )

    if "relay_mode" in fields and payload.relay_mode is not None:
        row.relay_mode = payload.relay_mode
    if "relay_url" in fields:
        raw = _clean(payload.relay_url)
        if raw is None:
            row.relay_url = None
            row.relay_token = None
        else:
            try:
                normalized = normalize_http_url(
                    raw,
                    field_name="relay_url",
                    allow_path=True,
                    # A single-household relay is the household's own
                    # infrastructure choice and may legitimately live on
                    # its own network. In multi-household mode relay_url is
                    # tenant-controlled but the network it can reach is the
                    # shared server's, not necessarily the tenant's own, so
                    # it gets the same internal-destination block
                    # webhook_url always has.
                    block_internal_destinations=deployment_mode() == "multi_household",
                )
            except ValueError as error:
                raise HTTPException(status_code=422, detail=str(error)) from error
            if row.relay_mode == "hosted_opaque" and not normalized.startswith("https://"):
                raise HTTPException(
                    status_code=422,
                    detail="hosted opaque relay URLs must use HTTPS",
                )
            if normalized != row.relay_url and relay_token_replacement is None:
                row.relay_token = None
            row.relay_url = normalized
    if relay_token_replacement is not None:
        row.relay_token = relay_token_replacement
    elif payload.clear_relay_token:
        row.relay_token = None

    for name in (
        "smtp_enabled",
        "smtp_port",
        "smtp_security",
        "smtp_recipients",
        "webhook_enabled",
    ):
        if name in fields and getattr(payload, name) is not None:
            setattr(row, name, getattr(payload, name))
    for name in ("smtp_username", "smtp_from_address"):
        if name in fields:
            cleaned = _clean(getattr(payload, name))
            if (
                name == "smtp_username"
                and cleaned != row.smtp_username
                and smtp_password_replacement is None
            ):
                row.smtp_password = None
            setattr(row, name, cleaned)
    if "smtp_host" in fields:
        smtp_host = _clean(payload.smtp_host)
        # Same tenant-egress boundary as relay_url above: a self-hosted mail
        # server on the household's own network is fine in single-household
        # mode, but in multi-household mode smtp_host is tenant-controlled
        # and must not be usable to probe the shared server's own network.
        if smtp_host is not None and deployment_mode() == "multi_household":
            reason = unsafe_tenant_host_reason(smtp_host)
            if reason is not None:
                raise HTTPException(status_code=422, detail=f"smtp_host {reason}")
        if smtp_host != row.smtp_host and smtp_password_replacement is None:
            row.smtp_password = None
        row.smtp_host = smtp_host
    if smtp_password_replacement is not None:
        row.smtp_password = smtp_password_replacement
    elif payload.clear_smtp_password:
        row.smtp_password = None

    if "webhook_url" in fields:
        raw = _clean(payload.webhook_url)
        if raw is None:
            row.webhook_url = None
            row.webhook_secret = None
        else:
            try:
                normalized = normalize_http_url(
                    raw,
                    field_name="webhook_url",
                    allow_path=True,
                    block_internal_destinations=True,
                )
            except ValueError as error:
                raise HTTPException(status_code=422, detail=str(error)) from error
            if normalized != row.webhook_url and webhook_secret_replacement is None:
                row.webhook_secret = None
            row.webhook_url = normalized
    if webhook_secret_replacement is not None:
        row.webhook_secret = webhook_secret_replacement
    elif payload.clear_webhook_secret:
        row.webhook_secret = None

    if row.relay_mode != "disabled" and not row.relay_url:
        raise HTTPException(status_code=422, detail="relay_url is required for push relay mode")
    if (
        row.relay_mode == "hosted_opaque"
        and row.relay_url
        and not row.relay_url.startswith("https://")
    ):
        raise HTTPException(
            status_code=422,
            detail="hosted opaque relay URLs must use HTTPS",
        )
    if row.smtp_enabled and not (row.smtp_host and row.smtp_from_address and row.smtp_recipients):
        raise HTTPException(
            status_code=422,
            detail="enabled SMTP requires host, from address, and recipients",
        )
    if row.smtp_enabled and row.smtp_username and not row.smtp_password:
        raise HTTPException(
            status_code=422,
            detail="enabled authenticated SMTP requires a password",
        )
    if row.webhook_enabled and not (row.webhook_url and row.webhook_secret):
        raise HTTPException(
            status_code=422,
            detail="enabled webhook requires webhook_url and an HMAC signing secret",
        )

    row.updated_at = datetime.now(UTC)
    if (
        row.relay_mode != previous_relay_mode
        or row.relay_url != previous_relay_url
        or row.relay_token != previous_relay_token
    ):
        # Relay handles are keyed by a hash of the bearer token used to
        # register them. Replacing or clearing the token, even with the
        # mode and URL unchanged, means wake requests signed with the new
        # token can no longer reach those handles.
        disabled_handles = []
        for subscription in session.scalars(
            select(PushSubscription).where(
                PushSubscription.household_id == principal.household_id,
                PushSubscription.enabled.is_(True),
            )
        ):
            subscription.enabled = False
            subscription.updated_at = row.updated_at
            disabled_handles.append(subscription.opaque_handle)
        if disabled_handles:
            # These handles were minted by the relay we just moved away
            # from. Sending them to the newly configured relay would leak
            # a handle to the wrong provider and, since it is no longer
            # recognized there, silently drop the caregiver wake -- cancel
            # them instead of letting the worker keep retrying.
            for delivery in session.scalars(
                select(NotificationDelivery).where(
                    NotificationDelivery.household_id == principal.household_id,
                    NotificationDelivery.channel == "push",
                    NotificationDelivery.status == "pending",
                    NotificationDelivery.recipient_key.in_(disabled_handles),
                )
            ):
                delivery.status = "cancelled"
                delivery.last_error = "push relay changed before delivery"
    if previous_webhook_url is not None and previous_webhook_url != row.webhook_url:
        for delivery in session.scalars(
            select(NotificationDelivery).where(
                NotificationDelivery.household_id == principal.household_id,
                NotificationDelivery.channel == "webhook",
                NotificationDelivery.status.in_(["pending", "failed"]),
            )
        ):
            delivery.status = "cancelled"
            delivery.last_error = "webhook destination changed before delivery"
    removed_smtp_recipients = set(previous_smtp_recipients) - set(row.smtp_recipients)
    if removed_smtp_recipients:
        # The delivery worker retries a pending row using its own stored
        # recipient_key, never rechecking current settings -- a removed
        # recipient (no longer wanted, or simply mistyped and corrected)
        # would otherwise keep receiving mail indefinitely.
        for delivery in session.scalars(
            select(NotificationDelivery).where(
                NotificationDelivery.household_id == principal.household_id,
                NotificationDelivery.channel == "smtp",
                NotificationDelivery.status == "pending",
                NotificationDelivery.recipient_key.in_(removed_smtp_recipients),
            )
        ):
            delivery.status = "cancelled"
            delivery.last_error = "recipient removed from SMTP settings before delivery"
    household = session.get(Household, principal.household_id)
    if household is not None:
        household.push_relay_enabled = row.relay_mode != "disabled"
    session.flush()
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "notification.settings.updated",
        "household",
        principal.household_id,
        {
            "relay_mode": row.relay_mode,
            "smtp_enabled": row.smtp_enabled,
            "webhook_enabled": row.webhook_enabled,
        },
    )
    return _settings_response(row)


@router.get("/deliveries", response_model=list[NotificationDeliveryResponse])
def list_deliveries(
    principal: RequireManager,
    limit: int = Query(default=100, ge=1, le=500),
    session: Session = Depends(get_db),
) -> list[NotificationDelivery]:
    return list(
        session.scalars(
            select(NotificationDelivery)
            .where(NotificationDelivery.household_id == principal.household_id)
            .order_by(NotificationDelivery.created_at.desc())
            .limit(limit)
        )
    )


@router.post(
    "/deliveries/{delivery_id}/retry",
    response_model=NotificationDeliveryResponse,
)
def retry_delivery(
    delivery_id: UUID,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> NotificationDelivery:
    delivery = session.scalar(
        select(NotificationDelivery)
        .where(
            NotificationDelivery.id == delivery_id,
            NotificationDelivery.household_id == principal.household_id,
        )
        .with_for_update()
    )
    if delivery is None:
        raise HTTPException(status_code=404, detail="notification delivery not found")
    alert = session.get(CaregiverAlert, delivery.alert_id)
    if alert is None or alert.status != "open":
        raise HTTPException(status_code=409, detail="caregiver alert is no longer open")
    if delivery.status != "failed":
        raise HTTPException(
            status_code=409,
            detail="only failed notification deliveries can be retried",
        )
    if delivery.recipient_key == "configuration-missing":
        raise HTTPException(
            status_code=409,
            detail="configure this channel; the reminder worker will queue its destinations",
        )
    delivery.status = "pending"
    delivery.attempts = 0
    delivery.next_attempt_at = datetime.now(UTC)
    delivery.delivered_at = None
    delivery.last_error = None
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "notification.delivery_retried",
        "notification_delivery",
        delivery.id,
        {"channel": delivery.channel, "alert_id": str(delivery.alert_id)},
    )
    session.flush()
    return delivery
