from datetime import UTC, datetime, timedelta
from zoneinfo import TZPATH, ZoneInfo, reset_tzpath

import pytest

from dosehearth.schemas import SetupRequest


@pytest.mark.parametrize("name", ["UTC", "Asia/Kolkata", "Asia/Calcutta", "America/New_York"])
def test_setup_resolves_iana_zones_without_system_database(name):
    reset_tzpath(())
    ZoneInfo.clear_cache()
    try:
        setup = SetupRequest(
            household_name="Timezone probe",
            default_timezone=name,
            manager_login_name="manager",
            manager_display_name="Manager",
            manager_password="disposable-timezone-test-password",
        )
        assert setup.default_timezone == name
        india = datetime(2026, 10, 3, tzinfo=UTC).astimezone(ZoneInfo("Asia/Kolkata"))
        assert india.utcoffset() == timedelta(hours=5, minutes=30)
        new_york = ZoneInfo("America/New_York")
        assert datetime(2026, 1, 1, tzinfo=UTC).astimezone(new_york).utcoffset() == timedelta(
            hours=-5
        )
        assert datetime(2026, 7, 1, tzinfo=UTC).astimezone(new_york).utcoffset() == timedelta(
            hours=-4
        )
    finally:
        reset_tzpath(TZPATH)
        ZoneInfo.clear_cache()
