"""Visits per pet, from the device's own verdict (PET_POTTY_EVENT).

Pure Python, no Home Assistant imports.

The device sends PET_POTTY_EVENT when a recognised cat has left:
`startTime` (ms), `duration` (s) and `petId`. The weight is not in it; it
comes from the scale (DEVICE_WEIGHT_EVENT, whose last series of a visit can
arrive after the event) or else the AI detections during the visit
(`obsWeight`). Their time stamps tie them to the visit.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from statistics import median
from typing import Any

# Detections this long after the end of the visit still count for its weight.
WEIGHT_SLACK_MS = 5000
# Below this the drum is empty (or a paw on the edge).
MIN_WEIGHT_G = 100.0
# Weights kept: the scale sends 15 values every ~18 s, the AI one every ~8 s
# while a cat is inside.
KEEP_SAMPLES = 256
# A weight series that arrives this long after the visit still counts.
LATE_WEIGHT_MS = 60_000


@dataclass(slots=True)
class PetVisits:
    """What is known about one pet's visits to one device."""

    last_start: int | None = None  # ms since epoch
    last_duration: int | None = None  # seconds
    last_weight: float | None = None  # grams
    day: str | None = None  # local day of `count`, YYYY-MM-DD
    count: int = 0

    def as_dict(self) -> dict[str, Any]:
        """Serialize for storage."""
        return {
            "last_start": self.last_start,
            "last_duration": self.last_duration,
            "last_weight": self.last_weight,
            "day": self.day,
            "count": self.count,
        }

    @classmethod
    def from_dict(cls, data: Any) -> PetVisits | None:
        """Restore from storage; None if it is not usable."""
        if not isinstance(data, dict):
            return None
        visits = cls()
        if _int(data.get("last_start")):
            visits.last_start = data["last_start"]
        if _int(data.get("last_duration")):
            visits.last_duration = data["last_duration"]
        if isinstance(weight := data.get("last_weight"), int | float) and not (
            isinstance(weight, bool)
        ):
            visits.last_weight = float(weight)
        if isinstance(day := data.get("day"), str):
            visits.day = day
        if _int(data.get("count")):
            visits.count = data["count"]
        return visits


def _int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def scale_samples(payload: dict[str, Any]) -> list[tuple[int, float]]:
    """Time (ms) and net weight (g) of each value of a DEVICE_WEIGHT_EVENT.

    `content` is a series of about 15 values from `execTime` (start) to `ts`
    (sent), evenly spaced; `tareValue` is the empty drum. Only values of at
    least MIN_WEIGHT_G above the tare are returned.
    """
    first, last, tare = (
        payload.get("execTime"),
        payload.get("ts"),
        payload.get("tareValue"),
    )
    values = [
        item.get("weight")
        for item in payload.get("content") or ()
        if isinstance(item, dict)
    ]
    if not (_int(first) and _int(last) and _number(tare) and values):
        return []
    step = (last - first) / len(values)
    samples = []
    for index, weight in enumerate(values):
        if _number(weight) and weight - tare >= MIN_WEIGHT_G:
            samples.append((int(first + step * (index + 1)), float(weight - tare)))
    return samples


def _number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


class WeightLog:
    """Recent weights by time: the scale's series and the AI's `obsWeight`.

    The scale is preferred: the AI reports 0 at times while the scale shows
    the cat.
    """

    def __init__(self) -> None:
        """Start empty."""
        self._scale: deque[tuple[int, float]] = deque(maxlen=KEEP_SAMPLES)
        self._ai: deque[tuple[int, float]] = deque(maxlen=KEEP_SAMPLES)

    def add_scale(self, payload: dict[str, Any]) -> None:
        """Take the values of a DEVICE_WEIGHT_EVENT payload."""
        self._scale.extend(scale_samples(payload))

    def add_detections(self, payload: dict[str, Any]) -> None:
        """Take the weights of an AI_DETECTION_EVENTS payload."""
        stamp = payload.get("ts")
        if not _int(stamp):
            return
        for result in payload.get("results") or ():
            if not isinstance(result, dict):
                continue
            weight = result.get("obsWeight")
            if _number(weight) and weight >= MIN_WEIGHT_G:
                self._ai.append((stamp, float(weight)))

    def during(self, start_ms: int, duration_s: int) -> float | None:
        """Median weight from `start_ms` to the end of the visit."""
        end = start_ms + duration_s * 1000 + WEIGHT_SLACK_MS
        for samples in (self._scale, self._ai):
            values = [weight for stamp, weight in samples if start_ms <= stamp <= end]
            if values:
                return round(median(values), 1)
        return None


def potty_event(payload: dict[str, Any]) -> tuple[int, int, int] | None:
    """Pet ID, start (ms) and duration (s) of a PET_POTTY_EVENT payload."""
    pet_id = payload.get("petId")
    start = payload.get("startTime")
    duration = payload.get("duration")
    if not (_int(pet_id) and pet_id > 0 and _int(start)):
        return None
    return pet_id, start, duration if _int(duration) else 0
