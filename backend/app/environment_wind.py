"""Compact observed and forecast wind context for arbitrary map locations."""

from __future__ import annotations

from collections import defaultdict
from math import asin, cos, radians, sin, sqrt

from .data import READINGS_BY_TURBINE, gis_assignment, turbines
from .day_period import filter_readings, normalise_day_period
from .open_meteo import point_wind_window


def _distance_km(latitude: float, longitude: float, asset: dict) -> float:
    earth_radius_km = 6371.0088
    latitude_delta = radians(float(asset["lat"]) - latitude)
    longitude_delta = radians(float(asset["lon"]) - longitude)
    left = sin(latitude_delta / 2) ** 2
    right = cos(radians(latitude)) * cos(radians(float(asset["lat"]))) * sin(longitude_delta / 2) ** 2
    return earth_radius_km * 2 * asin(sqrt(left + right))


def _observed_stats(rows: list[dict]) -> dict | None:
    available = [row for row in rows if row.get("wind_speed") is not None]
    if not available:
        return None
    return {
        "average": round(sum(float(row["wind_speed"]) for row in available) / len(available), 3),
        "minimum": round(min(float(row.get("wind_speed_min", row["wind_speed"])) for row in available), 3),
        "maximum": round(max(float(row.get("wind_speed_max", row["wind_speed"])) for row in available), 3),
        "start_date": min(row["timestamp"][:10] for row in available),
        "end_date": max(row["timestamp"][:10] for row in available),
        "days": len({row["timestamp"][:10] for row in available}),
        "samples": len(available),
    }


def _daily_observed_stats(rows: list[dict]) -> list[dict]:
    grouped: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        if row.get("wind_speed") is not None:
            grouped[row["timestamp"][:10]].append(row)
    return [
        {
            "date": observed_on,
            "average": round(sum(float(row["wind_speed"]) for row in day_rows) / len(day_rows), 3),
            "minimum": round(min(float(row.get("wind_speed_min", row["wind_speed"])) for row in day_rows), 3),
            "maximum": round(max(float(row.get("wind_speed_max", row["wind_speed"])) for row in day_rows), 3),
            "samples": len(day_rows),
        }
        for observed_on, day_rows in sorted(grouped.items())
        if day_rows
    ]


def _forecast_stats(rows: list[dict]) -> dict | None:
    if not rows:
        return None
    return {
        "average": round(sum(float(row["wind_speed"]) for row in rows) / len(rows), 3),
        "minimum": round(min(float(row["lower"]) for row in rows), 3),
        "maximum": round(max(float(row["upper"]) for row in rows), 3),
        "start_date": rows[0]["date"],
        "end_date": rows[-1]["date"],
        "days": len(rows),
    }


def _live_forecast_rows(live_daily: list[dict]) -> list[dict]:
    """Normalize the Open-Meteo point forecast without mast adjustment."""
    return [
        {
            "date": row["date"],
            "wind_speed": round(max(0.0, float(row["average"])), 3),
            "lower": round(max(0.0, float(row["minimum"])), 3),
            "upper": round(max(0.0, float(row["maximum"])), 3),
        }
        for row in live_daily
    ]


def build_environment_wind_summary(
    latitude: float,
    longitude: float,
    live_window: dict | None = None,
    day_period: str = "full_day",
) -> dict:
    period = normalise_day_period(day_period)
    assets = turbines()
    nearest = min(assets, key=lambda asset: _distance_km(latitude, longitude, asset))
    distance_km = _distance_km(latitude, longitude, nearest)
    area = gis_assignment(longitude, latitude)

    all_mast_rows = filter_readings(READINGS_BY_TURBINE[nearest["id"]], period)
    latest_dates = sorted({row["timestamp"][:10] for row in all_mast_rows})[-7:]
    mast_rows = [row for row in all_mast_rows if row["timestamp"][:10] in latest_dates]
    mast_observed = _observed_stats(mast_rows)

    live_error = None
    if live_window is None:
        try:
            live_window = point_wind_window(latitude, longitude, period)
        except Exception as error:  # Preserve observed mast context when the live provider is unavailable.
            live_window = {}
            live_error = str(error)
    live_observed = live_window.get("observed")
    live_forecast = live_window.get("forecast")
    live_daily = live_window.get("forecast_daily") or []
    forecast_daily = _live_forecast_rows(live_daily)
    point_forecast = _forecast_stats(forecast_daily)

    return {
        "point": {
            "latitude": round(latitude, 5),
            "longitude": round(longitude, 5),
            "region": area["region"],
            "district": area["district"],
        },
        "closest_wind_point": {
            "id": nearest["id"],
            "name": nearest["name"],
            "latitude": nearest["lat"],
            "longitude": nearest["lon"],
            "distance_km": round(distance_km, 2),
            "region": nearest.get("region"),
            "district": nearest.get("district"),
        },
        "observed": {
            "live": live_observed,
            "mast": mast_observed,
            "live_daily": live_window.get("observed_daily") or [],
            "mast_daily": _daily_observed_stats(mast_rows),
        },
        "forecast": {
            "live": live_forecast,
            "mast": None,
            "blended": point_forecast,
            "daily": forecast_daily,
        },
        "method": {
            "label": "Open-Meteo best-match live point forecast; no Wind Mast input",
            "live_weight_pct": 100 if live_daily else 0,
            "mast_weight_pct": 0,
            "mast_model": None,
            "mast_model_mae": None,
            "live_available": bool(live_daily),
            "live_error": live_error,
            "day_period": period,
        },
    }
