"""Durable, thread-safe display preferences shared by every user."""

from __future__ import annotations

import json
import os
from pathlib import Path
from threading import RLock

from .day_period import VALID_DAY_PERIODS


DEFAULT_STORE = Path(
    os.getenv(
        "SYSTEM_PREFERENCES_PATH",
        "/tmp/zetdc-wtms/system_preferences.json"
        if os.getenv("VERCEL")
        else str(Path(__file__).resolve().parents[1] / "data" / "system_preferences.json"),
    )
)
VALID_WIND_MEASURES = {"mps", "knots", "mph", "kmh"}
DEFAULT_PREFERENCES = {"wind_measure": "mps", "day_period": "full_day"}


class SystemPreferencesStore:
    def __init__(self, path: Path = DEFAULT_STORE):
        self.path = path
        self._lock = RLock()
        self._cached: dict | None = None

    @staticmethod
    def _normalise(payload: dict | None) -> dict:
        measure = (payload or {}).get("wind_measure")
        day_period = (payload or {}).get("day_period")
        return {
            "wind_measure": measure if measure in VALID_WIND_MEASURES else "mps",
            "day_period": day_period if day_period in VALID_DAY_PERIODS else "full_day",
        }

    def get(self) -> dict:
        with self._lock:
            if self._cached is not None:
                return dict(self._cached)
            if not self.path.exists():
                self._cached = dict(DEFAULT_PREFERENCES)
                return dict(self._cached)
            try:
                with self.path.open(encoding="utf-8") as source:
                    self._cached = self._normalise(json.load(source))
            except (OSError, ValueError, TypeError):
                self._cached = dict(DEFAULT_PREFERENCES)
            return dict(self._cached)

    def save(self, payload: dict) -> dict:
        with self._lock:
            preferences = self._normalise({**self.get(), **payload})
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(f"{self.path.suffix}.tmp")
            with temporary.open("w", encoding="utf-8") as target:
                json.dump(preferences, target, indent=2)
                target.write("\n")
            temporary.replace(self.path)
            self._cached = preferences
        return preferences


system_preferences = SystemPreferencesStore()
