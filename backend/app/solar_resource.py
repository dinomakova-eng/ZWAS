"""Local Global Solar Atlas values for arbitrary Zimbabwe map locations."""

from __future__ import annotations

import gzip
import json
from functools import lru_cache
from math import floor
from pathlib import Path

from .data import gis_assignment


DATASET = Path(__file__).resolve().parents[1] / "data" / "solar_resource_grid.json.gz"


@lru_cache(maxsize=1)
def _dataset() -> dict:
    with gzip.open(DATASET, "rt", encoding="utf-8") as source:
        return json.load(source)


def _interpolated_value(values: list[float | None], grid: dict, latitude: float, longitude: float) -> float | None:
    cols = int(grid["cols"])
    rows = int(grid["rows"])
    cell_size = float(grid["cell_size"])
    column = (longitude - float(grid["west"])) / cell_size - 0.5
    row = (float(grid["north"]) - latitude) / cell_size - 0.5
    left = floor(column)
    top = floor(row)
    weighted_total = 0.0
    weight_total = 0.0
    for grid_row, row_weight in ((top, 1 - (row - top)), (top + 1, row - top)):
        for grid_column, column_weight in ((left, 1 - (column - left)), (left + 1, column - left)):
            if not (0 <= grid_row < rows and 0 <= grid_column < cols):
                continue
            value = values[grid_row * cols + grid_column]
            weight = row_weight * column_weight
            if value is not None and weight > 0:
                weighted_total += float(value) * weight
                weight_total += weight
    return weighted_total / weight_total if weight_total else None


def solar_resource_at(latitude: float, longitude: float) -> dict | None:
    payload = _dataset()
    grid = payload["grid"]
    if not (
        float(grid["south"]) <= latitude <= float(grid["north"])
        and float(grid["west"]) <= longitude <= float(grid["east"])
    ):
        return None

    sampled = {
        key: _interpolated_value(values, grid, latitude, longitude)
        for key, values in payload["values"].items()
    }
    if any(value is None for value in sampled.values()):
        return None

    area = gis_assignment(longitude, latitude)
    return {
        "latitude": round(latitude, 5),
        "longitude": round(longitude, 5),
        "region": area["region"],
        "district": area["district"],
        "ghi_kwh_m2_day": round(sampled["ghi"], 3),
        "dni_kwh_m2_day": round(sampled["dni"], 3),
        "pvout_kwh_kwp_day": round(sampled["pvout"], 3),
        "period": payload["metadata"]["period"],
        "source": payload["metadata"]["source"],
        "provider": payload["metadata"]["provider"],
        "source_last_modified": payload["metadata"]["source_last_modified"],
        "downloaded_at": payload["metadata"]["downloaded_at"],
        "resolution_degrees": grid["cell_size"],
    }
