#!/usr/bin/env python3
"""Build the local Zimbabwe solar grid and GHI map overlay.

The source archive is the country AAIGRID download from the Global Solar Atlas:

    Zimbabwe_GISdata_LTAym_AvgDailyTotals_GlobalSolarAtlas-v2_AAIGRID.zip

GHI and DNI are supplied at 0.0025 degrees and PVOUT at 0.008333 degrees.
The application artifact averages them to a common 0.025-degree grid, which is
small enough to ship with the prototype while retaining useful national-map
screening detail.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import struct
import zlib
from datetime import date
from pathlib import Path
from zipfile import ZipFile


TARGET_CELL_SIZE = 0.025
LAYERS = {
    "ghi": ("GHI.asc", 10),
    "dni": ("DNI.asc", 10),
    "pvout": ("PVOUT.asc", 3),
}


def _archive_member(archive: ZipFile, filename: str) -> str:
    matches = [name for name in archive.namelist() if name.endswith(f"/{filename}")]
    if len(matches) != 1:
        raise ValueError(f"Expected one {filename} in the source archive, found {len(matches)}")
    return matches[0]


def _read_header(stream) -> dict[str, float]:
    header: dict[str, float] = {}
    for _ in range(6):
        key, value = stream.readline().decode("ascii").split()
        header[key.lower()] = float(value)
    return header


def _averaged_grid(archive: ZipFile, filename: str, factor: int) -> tuple[dict[str, float], list[float | None]]:
    with archive.open(_archive_member(archive, filename)) as stream:
        header = _read_header(stream)
        source_cols = int(header["ncols"])
        source_rows = int(header["nrows"])
        if source_cols % factor or source_rows % factor:
            raise ValueError(f"{filename} dimensions are not divisible by {factor}")
        target_cols = source_cols // factor
        target_rows = source_rows // factor
        result: list[float | None] = []

        for _target_row in range(target_rows):
            totals = [0.0] * target_cols
            counts = [0] * target_cols
            for _ in range(factor):
                values = stream.readline().decode("ascii").split()
                if len(values) != source_cols:
                    raise ValueError(f"Unexpected row width in {filename}: {len(values)}")
                for source_col, text in enumerate(values):
                    value = float(text)
                    if math.isfinite(value):
                        target_col = source_col // factor
                        totals[target_col] += value
                        counts[target_col] += 1
            result.extend(round(totals[index] / counts[index], 4) if counts[index] else None for index in range(target_cols))

    return {
        "source_cols": source_cols,
        "source_rows": source_rows,
        "source_cell_size": header["cellsize"],
        "cols": target_cols,
        "rows": target_rows,
        "west": header["xllcorner"],
        "south": header["yllcorner"],
        "east": header["xllcorner"] + source_cols * header["cellsize"],
        "north": header["yllcorner"] + source_rows * header["cellsize"],
    }, result


def _interpolate(left: tuple[int, int, int], right: tuple[int, int, int], amount: float) -> tuple[int, int, int]:
    return tuple(round(left[index] + (right[index] - left[index]) * amount) for index in range(3))


def _solar_colour(value: float) -> tuple[int, int, int, int]:
    stops = [
        (0.0, (43, 44, 124)),
        (0.22, (0, 109, 186)),
        (0.45, (0, 166, 166)),
        (0.67, (245, 213, 71)),
        (0.84, (245, 158, 11)),
        (1.0, (239, 68, 68)),
    ]
    amount = max(0.0, min(1.0, (value - 4.0) / 3.0))
    for index in range(1, len(stops)):
        if amount <= stops[index][0]:
            start_position, start_colour = stops[index - 1]
            end_position, end_colour = stops[index]
            local_amount = (amount - start_position) / (end_position - start_position)
            return (*_interpolate(start_colour, end_colour, local_amount), 218)
    return (*stops[-1][1], 218)


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    payload = kind + data
    return struct.pack(">I", len(data)) + payload + struct.pack(">I", zlib.crc32(payload) & 0xFFFFFFFF)


def _write_overlay(path: Path, cols: int, rows: int, values: list[float | None]) -> None:
    raw_rows = []
    for row in range(rows):
        pixels = bytearray()
        for value in values[row * cols:(row + 1) * cols]:
            pixels.extend((0, 0, 0, 0) if value is None else _solar_colour(value))
        raw_rows.append(b"\x00" + bytes(pixels))
    png = b"\x89PNG\r\n\x1a\n"
    png += _png_chunk(b"IHDR", struct.pack(">IIBBBBB", cols, rows, 8, 6, 0, 0, 0))
    png += _png_chunk(b"IDAT", zlib.compress(b"".join(raw_rows), 9))
    png += _png_chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)


def build(source: Path, data_output: Path, overlay_output: Path, downloaded_at: str) -> None:
    with ZipFile(source) as archive:
        grids: dict[str, list[float | None]] = {}
        grid_metadata: dict[str, dict[str, float]] = {}
        for key, (filename, factor) in LAYERS.items():
            grid_metadata[key], grids[key] = _averaged_grid(archive, filename, factor)

    common = grid_metadata["ghi"]
    expected = (common["cols"], common["rows"], common["west"], common["south"], common["east"], common["north"])
    for key, metadata in grid_metadata.items():
        actual = (metadata["cols"], metadata["rows"], metadata["west"], metadata["south"], metadata["east"], metadata["north"])
        if any(abs(float(left) - float(right)) > 0.0001 for left, right in zip(expected, actual)):
            raise ValueError(f"{key} did not align with the common grid")

    payload = {
        "metadata": {
            "source": "Global Solar Atlas 2.0",
            "provider": "World Bank / ESMAP / Solargis",
            "source_file": source.name,
            "source_last_modified": "2019-10-22T17:13:46Z",
            "downloaded_at": downloaded_at,
            "period": "long-term average of daily totals",
            "license": "Creative Commons Attribution 4.0",
            "units": {
                "ghi": "kWh/m2/day",
                "dni": "kWh/m2/day",
                "pvout": "kWh/kWp/day",
            },
            "original_resolution_degrees": {key: metadata["source_cell_size"] for key, metadata in grid_metadata.items()},
        },
        "grid": {
            "cols": int(common["cols"]),
            "rows": int(common["rows"]),
            "west": common["west"],
            "south": common["south"],
            "east": common["east"],
            "north": common["north"],
            "cell_size": TARGET_CELL_SIZE,
        },
        "values": grids,
    }
    data_output.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(data_output, "wt", encoding="utf-8", compresslevel=9) as output:
        json.dump(payload, output, separators=(",", ":"), allow_nan=False)
    _write_overlay(overlay_output, int(common["cols"]), int(common["rows"]), grids["ghi"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Global Solar Atlas Zimbabwe AAIGRID zip")
    parser.add_argument("--data-output", type=Path, default=Path("backend/data/solar_resource_grid.json.gz"))
    parser.add_argument("--overlay-output", type=Path, default=Path("frontend/public/gis/zimbabwe-solar-ghi.png"))
    parser.add_argument("--downloaded-at", default=date.today().isoformat())
    args = parser.parse_args()
    build(args.source, args.data_output, args.overlay_output, args.downloaded_at)


if __name__ == "__main__":
    main()
