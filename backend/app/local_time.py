"""Calendar helpers for dates as one user sees them.

Timestamps are stored as naive UTC, but "what did I watch on the 3rd" means the user's own
calendar day. Buckets are converted in SQL (`local_ts`); ranges are computed here and
compared against the raw column, which keeps range filters on the `(user_id, started_at)`
index and keeps the zone name out of SQL that other code compiles and caches.
"""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func

MAX_TZ_NAME_LENGTH = 64


def resolve_tz(name: str | None) -> str:
    """Return a usable IANA zone name; None or empty means UTC. Raises ValueError."""
    if not name:
        return 'UTC'
    if len(name) > MAX_TZ_NAME_LENGTH:
        msg = 'Time zone name too long'
        raise ValueError(msg)
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as e:
        msg = f'Unknown time zone: {name}'
        raise ValueError(msg) from e
    return name


def _utc_naive(day: date, zone: ZoneInfo) -> datetime:
    local_midnight = datetime(day.year, day.month, day.day, tzinfo=zone)
    return local_midnight.astimezone(UTC).replace(tzinfo=None)


def local_bounds_utc(
    tz: str, year: int, month: int | None = None, day: int | None = None
) -> tuple[datetime, datetime]:
    """Half-open naive-UTC range covering a local year, month or day.

    Built from local midnights, so a day across a DST change is 23 or 25 hours long.
    """
    zone = ZoneInfo(tz)
    if month is None:
        start, end = date(year, 1, 1), date(year + 1, 1, 1)
    elif day is None:
        start = date(year, month, 1)
        end = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    else:
        start = date(year, month, day)
        end = start + timedelta(days=1)
    return _utc_naive(start, zone), _utc_naive(end, zone)


def day_bounds_utc(tz: str, day: date) -> tuple[datetime, datetime]:
    return local_bounds_utc(tz, day.year, day.month, day.day)


def today_in(tz: str) -> date:
    return datetime.now(ZoneInfo(tz)).date()


def to_local(value: datetime, tz: str) -> datetime:
    """A naive-UTC timestamp as naive local wall time."""
    return value.replace(tzinfo=UTC).astimezone(ZoneInfo(tz)).replace(tzinfo=None)


def local_ts(column, tz: str):
    """SQL for `column` (naive UTC) as naive local wall time in `tz`."""
    return func.timezone(tz, func.timezone('UTC', column))
