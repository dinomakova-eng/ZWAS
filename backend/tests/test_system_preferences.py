from pathlib import Path

from app.system_preferences import SystemPreferencesStore


def test_system_preferences_default_to_metres_per_second(tmp_path: Path):
    store = SystemPreferencesStore(tmp_path / "preferences.json")
    assert store.get() == {"wind_measure": "mps", "day_period": "full_day"}


def test_system_preferences_round_trip_supported_wind_measure(tmp_path: Path):
    store = SystemPreferencesStore(tmp_path / "preferences.json")
    assert store.save({"wind_measure": "knots"}) == {"wind_measure": "knots", "day_period": "full_day"}
    assert store.get() == {"wind_measure": "knots", "day_period": "full_day"}


def test_system_preferences_reject_unknown_measure_by_falling_back(tmp_path: Path):
    store = SystemPreferencesStore(tmp_path / "preferences.json")
    assert store.save({"wind_measure": "beaufort"}) == {"wind_measure": "mps", "day_period": "full_day"}


def test_system_preferences_preserve_wind_measure_when_day_period_changes(tmp_path: Path):
    store = SystemPreferencesStore(tmp_path / "preferences.json")
    store.save({"wind_measure": "kmh"})

    assert store.save({"day_period": "night"}) == {"wind_measure": "kmh", "day_period": "night"}
    assert store.get() == {"wind_measure": "kmh", "day_period": "night"}
