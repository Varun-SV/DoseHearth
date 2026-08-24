from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from dosehearth.domain.inventory import ConversionGraph, StockLot, forecast_runout


def test_profile_creation_rejects_unknown_timezone(
    client: TestClient,
    manager: dict[str, str],
) -> None:
    response = client.post(
        "/api/v1/profiles",
        headers=manager,
        json={
            "display_name": "Bad timezone",
            "profile_type": "adult",
            "timezone": "Not/A_Real_Timezone",
        },
    )

    assert response.status_code == 422, response.text
    assert "unknown IANA timezone" in response.json()["detail"]


def test_prn_preflight_can_select_one_of_multiple_rules(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    variant_id = str(uuid4())
    first_rule_id = str(uuid4())
    second_rule_id = str(uuid4())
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
                        "variant_id": variant_id,
                        "label": "PRN dose",
                        "prescribed_quantity": "1",
                        "prescribed_unit": "tablet",
                        "inventory_quantity": "1",
                        "inventory_unit": "tablet",
                    }
                ],
                "rules": [
                    {
                        "kind": "prn",
                        "rule_id": first_rule_id,
                        "dose_variant_id": variant_id,
                        "max_doses": 2,
                        "rolling_window_hours": "24",
                        "minimum_interval_hours": "4",
                    },
                    {
                        "kind": "prn",
                        "rule_id": second_rule_id,
                        "dose_variant_id": variant_id,
                        "max_doses": 1,
                        "rolling_window_hours": "8",
                        "minimum_interval_hours": "6",
                    },
                ],
            },
            "home_timezone": "Asia/Kolkata",
            "timezone_behavior": "home",
            "start_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
        },
    )
    assert response.status_code == 201, response.text
    regimen_id = response.json()["id"]

    ambiguous = client.get(
        f"/api/v1/doses/prn-check/{regimen_id}",
        headers=household["headers"],
    )
    assert ambiguous.status_code == 422, ambiguous.text
    assert "rule_id is required" in ambiguous.json()["detail"]

    selected = client.get(
        f"/api/v1/doses/prn-check/{regimen_id}",
        headers=household["headers"],
        params={"rule_id": first_rule_id},
    )
    assert selected.status_code == 200, selected.text
    assert selected.json()["permitted"] is True


def test_relative_preview_missing_anchor_returns_client_error(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    now = datetime.now(UTC)
    variant_id = str(uuid4())
    response = client.post(
        "/api/v1/schedule/preview",
        headers=household["headers"],
        json={
            "schedule": {
                "version": 2,
                "dose_variants": [
                    {
                        "variant_id": variant_id,
                        "label": "Breakfast dose",
                        "prescribed_quantity": "1",
                        "prescribed_unit": "tablet",
                        "inventory_quantity": "1",
                        "inventory_unit": "tablet",
                    }
                ],
                "rules": [
                    {
                        "kind": "relative",
                        "rule_id": str(uuid4()),
                        "dose_variant_id": variant_id,
                        "routine_anchor_id": str(uuid4()),
                        "offset_minutes": -30,
                        "recurrence": {
                            "kind": "daily",
                            "anchor_date": now.date().isoformat(),
                            "interval": 1,
                        },
                    }
                ],
            },
            "profile_id": household["profile"]["id"],
            "home_timezone": "Asia/Kolkata",
            "timezone_behavior": "home",
            "window_start": now.isoformat(),
            "window_end": (now + timedelta(days=2)).isoformat(),
        },
    )

    assert response.status_code == 422, response.text
    assert "missing routine anchor" in response.json()["detail"]


def test_expiring_today_stock_is_capped_at_local_midnight() -> None:
    as_of = datetime(2026, 8, 24, 12, 0, tzinfo=UTC)
    lot = StockLot(
        lot_id=uuid4(),
        quantity=Decimal("10"),
        unit="tablet",
        expires_on=as_of.date(),
    )

    result = forecast_runout(
        [lot],
        Decimal("1"),
        "tablet",
        ConversionGraph(),
        as_of=as_of,
    )

    assert result.days_remaining == Decimal("0.5")
    assert result.projected_runout_at == datetime(2026, 8, 25, 0, 0, tzinfo=UTC)


def test_omit_mode_keeps_verified_travel_context_segments(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    regimen = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {"kind": "fixed", "local_times": ["08:00", "20:00"]},
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "timezone_behavior": "travel_local",
            "start_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
        },
    )
    assert regimen.status_code == 201, regimen.text

    now = datetime.now(UTC)
    context_payload = {
        "profile_id": household["profile"]["id"],
        "timezone": "Europe/London",
        "effective_from": (now - timedelta(days=1)).isoformat(),
        "effective_until": (now + timedelta(days=2)).isoformat(),
        "note": "Verified travel",
    }
    preview = client.post(
        "/api/v1/travel-contexts/preview",
        headers=household["headers"],
        json=context_payload,
    )
    assert preview.status_code == 200, preview.text
    created = client.post(
        "/api/v1/travel-contexts",
        headers=household["headers"],
        json=context_payload,
    )
    assert created.status_code == 201, created.text

    response = client.get(
        "/api/v1/schedule/today",
        headers=household["headers"],
        params={
            "profile_id": household["profile"]["id"],
            "omit_unresolved_travel_local": "true",
        },
    )

    assert response.status_code == 200, response.text
    scheduled = response.json()
    assert scheduled
    assert regimen.json()["id"] in {item["regimen_id"] for item in scheduled}
    assert {item["timezone"] for item in scheduled} == {"Europe/London"}
