from app.data import daily_summaries_for
from app.day_period import filter_readings, timestamp_matches_day_period


ROWS = [
    {"turbine_id": 1, "timestamp": "2026-01-01T05:50:00+02:00", "wind_speed": 9.0},
    {"turbine_id": 1, "timestamp": "2026-01-01T06:00:00+02:00", "wind_speed": 3.0},
    {"turbine_id": 1, "timestamp": "2026-01-01T17:50:00+02:00", "wind_speed": 5.0},
    {"turbine_id": 1, "timestamp": "2026-01-01T18:00:00+02:00", "wind_speed": 7.0},
]


def test_day_period_boundaries_use_zimbabwe_local_clock():
    assert timestamp_matches_day_period(ROWS[0]["timestamp"], "night")
    assert timestamp_matches_day_period(ROWS[1]["timestamp"], "day")
    assert timestamp_matches_day_period(ROWS[2]["timestamp"], "day")
    assert timestamp_matches_day_period(ROWS[3]["timestamp"], "night")


def test_full_day_is_default_and_preserves_every_reading():
    assert filter_readings(ROWS, "full_day") == ROWS
    assert filter_readings(ROWS, "unknown") == ROWS


def test_daily_summaries_are_aggregated_from_selected_period_only():
    day = daily_summaries_for({1: ROWS}, 1, "day")[0]
    night = daily_summaries_for({1: ROWS}, 1, "night")[0]

    assert day["records"] == 2
    assert day["wind_speed"] == 4.0
    assert night["records"] == 2
    assert night["wind_speed"] == 8.0
