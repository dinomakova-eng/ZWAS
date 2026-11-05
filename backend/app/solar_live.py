"""Current Open-Meteo solar irradiance for the Africa environment map."""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from threading import Lock


OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
AFRICA_NORTH = 40.0
AFRICA_SOUTH = -40.0
AFRICA_WEST = -20.0
AFRICA_EAST = 55.0
GRID_STEP_DEGREES = 5.0
BATCH_SIZE = 70
CACHE_SECONDS = 20 * 60
CURRENT_VARIABLES = "shortwave_radiation,direct_normal_irradiance,diffuse_radiation,is_day"

_cache_lock = Lock()
_africa_cache: tuple[float, dict] | None = None


def _axis(start: float, stop: float, step: float) -> tuple[float, ...]:
    count = round(abs(stop - start) / step)
    direction = 1 if stop >= start else -1
    return tuple(round(start + direction * index * step, 5) for index in range(count + 1))


AFRICA_LATITUDES = _axis(AFRICA_NORTH, AFRICA_SOUTH, GRID_STEP_DEGREES)
AFRICA_LONGITUDES = _axis(AFRICA_WEST, AFRICA_EAST, GRID_STEP_DEGREES)


def _request_current(coordinates: list[tuple[float, float]]) -> list[dict]:
    params = {
        "latitude": ",".join(str(latitude) for latitude, _ in coordinates),
        "longitude": ",".join(str(longitude) for _, longitude in coordinates),
        "current": CURRENT_VARIABLES,
        "timezone": "UTC",
        "models": "best_match",
        "cell_selection": "nearest",
    }
    request = urllib.request.Request(
        f"{OPEN_METEO_URL}?{urllib.parse.urlencode(params)}",
        headers={"User-Agent": "ZETDC-WTMS/1.0"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return payload if isinstance(payload, list) else [payload]


def _current_value(location: dict, key: str) -> float | None:
    value = (location.get("current") or {}).get(key)
    try:
        return round(max(0.0, float(value)), 2)
    except (TypeError, ValueError):
        return None


def _fetch_africa_grid() -> dict:
    coordinates = [
        (latitude, longitude)
        for latitude in AFRICA_LATITUDES
        for longitude in AFRICA_LONGITUDES
    ]
    locations: list[dict] = []
    for offset in range(0, len(coordinates), BATCH_SIZE):
        batch = coordinates[offset:offset + BATCH_SIZE]
        returned = _request_current(batch)
        if len(returned) != len(batch):
            raise ValueError("Open-Meteo returned an incomplete Africa solar grid")
        locations.extend(returned)

    values = [_current_value(location, "shortwave_radiation") for location in locations]
    valid_times = sorted({
        str((location.get("current") or {}).get("time"))
        for location in locations
        if (location.get("current") or {}).get("time")
    })
    return {
        "metadata": {
            "source": "open_meteo_live_solar",
            "provider": "Open-Meteo",
            "provider_url": "https://open-meteo.com",
            "variable": "shortwave_radiation",
            "label": "Live shortwave solar radiation (GHI)",
            "unit": "W/m²",
            "period": "preceding-hour mean",
            "model": "best_match",
            "collected_at": datetime.now(timezone.utc).isoformat(),
            "valid_time": valid_times[-1] if valid_times else None,
            "cache_seconds": CACHE_SECONDS,
        },
        "grid": {
            "north": AFRICA_NORTH,
            "south": AFRICA_SOUTH,
            "west": AFRICA_WEST,
            "east": AFRICA_EAST,
            "step_degrees": GRID_STEP_DEGREES,
            "rows": len(AFRICA_LATITUDES),
            "cols": len(AFRICA_LONGITUDES),
            "latitudes": list(AFRICA_LATITUDES),
            "longitudes": list(AFRICA_LONGITUDES),
            "values_w_m2": values,
        },
    }


def live_solar_africa(force: bool = False) -> dict:
    """Return a short-lived Africa-wide grid, retaining the last good grid on failure."""
    global _africa_cache
    now = time.monotonic()
    if not force and _africa_cache and now - _africa_cache[0] < CACHE_SECONDS:
        return _africa_cache[1]
    with _cache_lock:
        now = time.monotonic()
        if not force and _africa_cache and now - _africa_cache[0] < CACHE_SECONDS:
            return _africa_cache[1]
        try:
            payload = _fetch_africa_grid()
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            if _africa_cache:
                stale = dict(_africa_cache[1])
                stale["metadata"] = {**stale["metadata"], "stale": True}
                _africa_cache = (now, stale)
                return stale
            raise
        _africa_cache = (now, payload)
        return payload


def live_solar_at(latitude: float, longitude: float) -> dict:
    location = _request_current([(latitude, longitude)])[0]
    current = location.get("current") or {}
    return {
        "latitude": round(latitude, 5),
        "longitude": round(longitude, 5),
        "ghi_w_m2": _current_value(location, "shortwave_radiation"),
        "dni_w_m2": _current_value(location, "direct_normal_irradiance"),
        "dhi_w_m2": _current_value(location, "diffuse_radiation"),
        "is_day": bool(current.get("is_day")),
        "observed_at": current.get("time"),
        "period": "preceding-hour mean",
        "source": "Open-Meteo live solar",
        "provider": "Open-Meteo",
        "unit": "W/m²",
    }
