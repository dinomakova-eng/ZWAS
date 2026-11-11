"""Shared, low-cost day/night classification for wind observations."""

from __future__ import annotations

from collections.abc import Iterable


VALID_DAY_PERIODS = {"full_day", "day", "night"}
DAY_START_HOUR = 6
NIGHT_START_HOUR = 18


def normalise_day_period(value: object) -> str:
    return value if isinstance(value, str) and value in VALID_DAY_PERIODS else "full_day"


def timestamp_matches_day_period(timestamp: str, day_period: str) -> bool:
    """Classify an ISO local timestamp without constructing datetime objects."""
    period = normalise_day_period(day_period)
    if period == "full_day":
        return True
    try:
        hour = int(timestamp[11:13])
    except (TypeError, ValueError):
        return False
    is_day = DAY_START_HOUR <= hour < NIGHT_START_HOUR
    return is_day if period == "day" else not is_day


def filter_readings(readings: Iterable[dict], day_period: str) -> list[dict]:
    period = normalise_day_period(day_period)
    if period == "full_day":
        return list(readings)
    return [
        reading for reading in readings
        if timestamp_matches_day_period(str(reading.get("timestamp", "")), period)
    ]
