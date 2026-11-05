from app import solar_live


def _location(latitude: float, longitude: float, value: float = 640.0) -> dict:
    return {
        "latitude": latitude,
        "longitude": longitude,
        "current": {
            "time": "2026-11-05T12:00",
            "shortwave_radiation": value,
            "direct_normal_irradiance": value + 120,
            "diffuse_radiation": value / 4,
            "is_day": 1,
        },
    }


def test_live_solar_africa_returns_regular_current_grid(monkeypatch):
    batches: list[int] = []

    def fake_request(coordinates):
        batches.append(len(coordinates))
        return [_location(latitude, longitude) for latitude, longitude in coordinates]

    monkeypatch.setattr(solar_live, "_request_current", fake_request)
    monkeypatch.setattr(solar_live, "_africa_cache", None)

    payload = solar_live.live_solar_africa(force=True)
    grid = payload["grid"]

    assert grid["north"] == 40.0
    assert grid["south"] == -40.0
    assert grid["west"] == -20.0
    assert grid["east"] == 55.0
    assert len(grid["values_w_m2"]) == grid["rows"] * grid["cols"]
    assert all(value == 640.0 for value in grid["values_w_m2"])
    assert sum(batches) == grid["rows"] * grid["cols"]
    assert max(batches) <= solar_live.BATCH_SIZE
    assert payload["metadata"]["valid_time"] == "2026-11-05T12:00"


def test_live_solar_point_exposes_current_irradiance(monkeypatch):
    monkeypatch.setattr(
        solar_live,
        "_request_current",
        lambda coordinates: [_location(*coordinates[0], value=712.25)],
    )

    payload = solar_live.live_solar_at(-17.8292, 31.0522)

    assert payload["ghi_w_m2"] == 712.25
    assert payload["dni_w_m2"] == 832.25
    assert payload["dhi_w_m2"] == 178.06
    assert payload["is_day"] is True
    assert payload["unit"] == "W/m²"


def test_live_solar_africa_retains_last_good_grid_when_refresh_fails(monkeypatch):
    cached = {
        "metadata": {"provider": "Open-Meteo", "valid_time": "2026-11-05T12:00"},
        "grid": {"values_w_m2": [640.0]},
    }

    def fail_refresh():
        raise OSError("offline")

    monkeypatch.setattr(solar_live, "_africa_cache", (0.0, cached))
    monkeypatch.setattr(solar_live, "_fetch_africa_grid", fail_refresh)

    payload = solar_live.live_solar_africa(force=True)

    assert payload["metadata"]["stale"] is True
    assert payload["grid"]["values_w_m2"] == [640.0]
    assert solar_live._africa_cache is not None
    assert solar_live._africa_cache[1] is payload
