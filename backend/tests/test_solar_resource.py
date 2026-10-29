from app.solar_resource import solar_resource_at


def test_solar_resource_returns_requested_atlas_metrics_for_harare():
    resource = solar_resource_at(-17.8292, 31.0522)

    assert resource is not None
    assert resource["latitude"] == -17.8292
    assert resource["longitude"] == 31.0522
    assert 4.5 < resource["ghi_kwh_m2_day"] < 6.5
    assert 3.5 < resource["dni_kwh_m2_day"] < 7.0
    assert 3.5 < resource["pvout_kwh_kwp_day"] < 5.5
    assert resource["source"] == "Global Solar Atlas 2.0"
    assert resource["district"] != "Unassigned"


def test_solar_resource_rejects_points_outside_zimbabwe_coverage():
    assert solar_resource_at(-25.75, 28.19) is None
