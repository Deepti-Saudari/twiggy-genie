"""Opening-hours and restaurant availability evaluation service (T05).

Rules:
- A restaurant with ``is_open=False`` is ALWAYS marked ``is_orderable_now=False``.
- Overnight schedules (e.g., ``18:00-02:00`` where ``close < open``) wrap past midnight.
- All comparisons convert ``now`` into the configured IANA timezone (default ``Asia/Kolkata``).
- Wall-clock opening-hours enforcement honors ``ENFORCE_OPEN_HOURS`` (default ``False``).
- Malformed ``open_hours`` strings never crash; they return ``within_open_hours=None``
  and fail closed if ``enforce_open_hours=True``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, time
from zoneinfo import ZoneInfo

from backend.app.db import utcnow
from backend.app.security import ensure_utc

_OPEN_HOURS_RE = re.compile(r"^(\d{2}):(\d{2})-(\d{2}):(\d{2})$")


@dataclass(frozen=True)
class RestaurantStatus:
    """Evaluated availability snapshot for a restaurant at a given instant."""

    is_open: bool
    open_hours: str
    within_open_hours: bool | None
    is_orderable_now: bool
    status_reason: str | None
    timezone: str
    checked_at_local: str


def parse_open_hours(open_hours: str | None) -> tuple[time, time, bool] | None:
    """Parse ``HH:MM-HH:MM`` into ``(open_time, close_time, is_overnight)``.

    Returns ``None`` on malformed strings or out-of-range hour/minute values.
    """
    if not isinstance(open_hours, str):
        return None
    match = _OPEN_HOURS_RE.fullmatch(open_hours.strip())
    if not match:
        return None

    open_h, open_m, close_h, close_m = (int(part) for part in match.groups())
    if not (0 <= open_h <= 23 and 0 <= open_m <= 59):
        return None
    if not (0 <= close_h <= 23 and 0 <= close_m <= 59):
        return None

    open_t = time(open_h, open_m)
    close_t = time(close_h, close_m)
    is_overnight = close_t < open_t
    return open_t, close_t, is_overnight


def is_within_open_hours(open_hours: str | None, local_time: time) -> bool | None:
    """Check whether ``local_time`` falls inside the ``open_hours`` window.

    Returns ``None`` when ``open_hours`` is malformed.
    For equal open and close times (e.g., ``00:00-00:00``), treats the
    window as open 24 hours.
    """
    parsed = parse_open_hours(open_hours)
    if parsed is None:
        return None

    open_t, close_t, is_overnight = parsed
    if open_t == close_t:
        return True
    if is_overnight:
        return local_time >= open_t or local_time < close_t
    return open_t <= local_time < close_t


def evaluate_restaurant_status(
    *,
    is_open: bool,
    open_hours: str,
    tz_name: str = "Asia/Kolkata",
    enforce_open_hours: bool = False,
    now: datetime | None = None,
) -> RestaurantStatus:
    """Compute deterministic restaurant availability at ``now`` in ``tz_name``."""
    tz = ZoneInfo(tz_name)
    instant_utc = ensure_utc(now) if now is not None else utcnow()
    local_dt = instant_utc.astimezone(tz)
    local_time = local_dt.time()
    within_hours = is_within_open_hours(open_hours, local_time)

    # Hard rule: is_open=False is never available for ordering.
    if not is_open:
        return RestaurantStatus(
            is_open=False,
            open_hours=open_hours,
            within_open_hours=within_hours,
            is_orderable_now=False,
            status_reason="RESTAURANT_CLOSED",
            timezone=tz_name,
            checked_at_local=local_dt.isoformat(),
        )

    if within_hours is None:
        if enforce_open_hours:
            return RestaurantStatus(
                is_open=True,
                open_hours=open_hours,
                within_open_hours=None,
                is_orderable_now=False,
                status_reason="INVALID_OPEN_HOURS",
                timezone=tz_name,
                checked_at_local=local_dt.isoformat(),
            )
        return RestaurantStatus(
            is_open=True,
            open_hours=open_hours,
            within_open_hours=None,
            is_orderable_now=True,
            status_reason="INVALID_OPEN_HOURS_IGNORED",
            timezone=tz_name,
            checked_at_local=local_dt.isoformat(),
        )

    if enforce_open_hours and not within_hours:
        return RestaurantStatus(
            is_open=True,
            open_hours=open_hours,
            within_open_hours=False,
            is_orderable_now=False,
            status_reason="OUTSIDE_OPEN_HOURS",
            timezone=tz_name,
            checked_at_local=local_dt.isoformat(),
        )

    return RestaurantStatus(
        is_open=True,
        open_hours=open_hours,
        within_open_hours=within_hours,
        is_orderable_now=True,
        status_reason=None,
        timezone=tz_name,
        checked_at_local=local_dt.isoformat(),
    )
