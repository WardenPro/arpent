"""The Hypothesis settings of every run of the suite (tests/hypothesis_profiles.py)."""
from __future__ import annotations

from hypothesis import HealthCheck, settings

from . import hypothesis_profiles  # noqa: F401 — the profiles under test


def test_no_property_is_failed_by_the_speed_of_the_machine():
    """In the profile in use, whichever it is: `default` locally, `ci` or `nightly`."""
    assert settings.default.deadline is None
    assert HealthCheck.too_slow in settings.default.suppress_health_check
