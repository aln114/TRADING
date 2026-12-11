"""IST time zone and the default (real) clock.

Global constraint: times use zoneinfo.ZoneInfo("Asia/Kolkata"). Windows ships no
IANA database, and installing `tzdata` would add a dependency, so when ZoneInfo
cannot find the zone we fall back to the fixed +05:30 offset. India has had no
daylight saving since 1945, so both give identical results for any trading date.
"""
from datetime import datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _load_ist() -> tzinfo:
    try:
        return ZoneInfo("Asia/Kolkata")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=5, minutes=30), "IST")


IST: tzinfo = _load_ist()


def ist_now() -> datetime:
    return datetime.now(IST)
