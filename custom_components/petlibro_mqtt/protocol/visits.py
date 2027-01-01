"""Visits per pet, from the device's own verdict (PET_POTTY_EVENT).

Pure Python, no Home Assistant imports.

The device sends PET_POTTY_EVENT when a recognised cat has left:
`startTime` (ms), `duration` (s) and `petId`. The rest is tied to the visit
by time:

- weight: the scale (DEVICE_WEIGHT_EVENT, whose last series of a visit can
  arrive after the event), else the AI detections (`obsWeight`);
- what the cat left: the AI's result types (`urination`, `soft_stool`, ...)
  during the visit;
- how much: the scale's tare after the visit minus the tare before it
  (experimental: the tare drifts by a few grams).
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
import math
from statistics import median
from typing import Any, TypeIs

# Detections this long after the end of the visit still count for it.
WEIGHT_SLACK_MS = 5000
# Below this the drum is empty (or a paw on the edge).
MIN_WEIGHT_G = 100.0
# Less than this is no weight of a cat: probably it was climbing in or out
# (seen: 258 g for a cat of 1.8 kg in a visit of 12 s).
MIN_PET_G = 500.0
# What a visit can leave in the drum. The tare moves by a few grams on its
# own (seen: -13 to +6 g); far outside this range the device took something
# else as its new empty drum (a toy that lay still was tared in at 2.6 kg).
MIN_WASTE_G = -50.0
MAX_WASTE_G = 500.0
# Samples kept: the scale sends 15 values every ~18 s, the AI one every ~8 s
# while a cat is inside.
KEEP_SAMPLES = 256
KEEP_SERIES = 64
# Data that arrives this long after the visit still counts for it.
LATE_WEIGHT_MS = 60_000
# Visits remembered per pet to count each one once.
RECENT_VISITS = 16
# A cat on the scale this long without PET_POTTY_EVENT is a visit the device
# gave to no pet. Shorter ones were a paw or the drum (seen: 1-3 s).
MIN_UNASSIGNED_S = 5
# PET_POTTY_EVENT belongs to a presence window if its start is this close.
# It comes up to 8 s before the scale reports the cat gone.
POTTY_MATCH_MS = 5000

URINATION = "urination"
DEFECATION = "defecation"


def kind_of(detection: str) -> str | None:
    """Urination or defecation for an AI result type, else None.

    Seen so far: `urination`, `soft_stool`. The app knows more findings
    (watery, bloody, worms); they are matched by their stem.
    """
    name = detection.lower()
    if "urin" in name or "pee" in name:
        return URINATION
    if any(stem in name for stem in ("stool", "poop", "feces", "faeces")):
        return DEFECATION
    return None


@dataclass(slots=True)
class VisitRecord:
    """One visit, kept so it can move to another pet later."""

    start: int  # ms since epoch
    duration: int  # seconds
    weight: float | None = None  # grams
    findings: list[str] = field(default_factory=list)
    waste: float | None = None  # grams

    def kinds(self) -> set[str]:
        """Urination and/or defecation in this visit."""
        return {kind for f in self.findings if (kind := kind_of(f))}

    def as_dict(self) -> dict[str, Any]:
        """Serialize for storage."""
        return {
            "start": self.start,
            "duration": self.duration,
            "weight": self.weight,
            "findings": list(self.findings),
            "waste": self.waste,
        }

    @classmethod
    def from_dict(cls, data: Any) -> VisitRecord | None:
        """Restore from storage; None if it is not usable."""
        if not isinstance(data, dict) or not _int(start := data.get("start")):
            return None
        duration, weight, waste = (data.get(k) for k in ("duration", "weight", "waste"))
        return cls(
            start,
            duration if _int(duration) else 0,
            float(weight) if _number(weight) else None,
            [f for f in _items(data.get("findings")) if isinstance(f, str)],
            float(waste) if _number(waste) else None,
        )


@dataclass(slots=True)
class PetVisits:
    """What is known about one pet's visits to one device."""

    last_start: int | None = None  # ms since epoch
    last_duration: int | None = None  # seconds
    last_weight: float | None = None  # grams
    # AI result types of the last visit (without "cat"), e.g. ["urination"].
    last_findings: list[str] = field(default_factory=list)
    # Grams left in the drum by the last visit (tare after minus before).
    last_waste: float | None = None
    day: str | None = None  # local day of the counts, YYYY-MM-DD
    count: int = 0
    urinations: int = 0
    defecations: int = 0
    # Start times (ms) of the visits counted last, newest last: a visit is
    # counted once, also when it comes again or late (after a reconnect the
    # device sends what it queued after newer messages).
    recent: list[int] = field(default_factory=list)
    # The last visits by start, newest last: what is left when one of them is
    # given to another pet.
    records: list[VisitRecord] = field(default_factory=list, compare=False)

    def add(self, record: VisitRecord, day: str) -> None:
        """Count a visit of the local day `day`."""
        if self.day is None or day > self.day:
            self.day, self.count = day, 0
            self.urinations = self.defecations = 0
        if day == self.day:
            # A late visit of an earlier day does not change today's counts.
            self.count += 1
            self.count_kinds(record.kinds(), 1)
        self.records.append(record)
        self.records.sort(key=lambda r: r.start)
        del self.records[:-RECENT_VISITS]
        if self.last_start is None or record.start >= self.last_start:
            self._set_last(record)

    def remove(
        self, first: int, last: int, day_of: Callable[[int], str]
    ) -> list[VisitRecord]:
        """Take back the visits that started from `first` to `last` (ms)."""
        taken = [r for r in self.records if first <= r.start <= last]
        if not taken:
            return []
        self.records = [r for r in self.records if r not in taken]
        for record in taken:
            if day_of(record.start) == self.day:
                self.count = max(0, self.count - 1)
                self.count_kinds(record.kinds(), -1)
        if self.last_start is not None and first <= self.last_start <= last:
            self._set_last(self.records[-1] if self.records else None)
        return taken

    def count_kinds(self, kinds: set[str], change: int) -> None:
        """Add `change` to the day's counts of these kinds."""
        if URINATION in kinds:
            self.urinations = max(0, self.urinations + change)
        if DEFECATION in kinds:
            self.defecations = max(0, self.defecations + change)

    def _set_last(self, record: VisitRecord | None) -> None:
        self.last_start = record.start if record else None
        self.last_duration = record.duration if record else None
        self.last_weight = record.weight if record else None
        self.last_findings = list(record.findings) if record else []
        self.last_waste = record.waste if record else None

    def counted(self, start: int) -> bool:
        """True if the visit starting at `start` was counted already."""
        return start in self.recent

    def remember(self, start: int) -> None:
        """Note a counted visit; keeps the last RECENT_VISITS."""
        self.recent.append(start)
        del self.recent[:-RECENT_VISITS]

    def as_dict(self) -> dict[str, Any]:
        """Serialize for storage."""
        return {
            "last_start": self.last_start,
            "last_duration": self.last_duration,
            "last_weight": self.last_weight,
            "last_findings": list(self.last_findings),
            "last_waste": self.last_waste,
            "day": self.day,
            "count": self.count,
            "urinations": self.urinations,
            "defecations": self.defecations,
            "recent": list(self.recent),
            "records": [record.as_dict() for record in self.records],
        }

    @classmethod
    def from_dict(cls, data: Any) -> PetVisits | None:
        """Restore from storage; None if it is not usable."""
        if not isinstance(data, dict):
            return None
        visits = cls()
        for name in (
            "last_start",
            "last_duration",
            "count",
            "urinations",
            "defecations",
        ):
            if _int(data.get(name)):
                setattr(visits, name, data[name])
        for name in ("last_weight", "last_waste"):
            if _number(data.get(name)):
                setattr(visits, name, float(data[name]))
        if isinstance(findings := data.get("last_findings"), list):
            visits.last_findings = [f for f in findings if isinstance(f, str)]
        if isinstance(day := data.get("day"), str):
            visits.day = day
        if isinstance(recent := data.get("recent"), list):
            visits.recent = [s for s in recent if _int(s)][-RECENT_VISITS:]
        elif visits.last_start is not None:
            # Saved before "recent" existed: at least the last visit.
            visits.recent = [visits.last_start]
        if isinstance(records := data.get("records"), list):
            visits.records = [r for r in map(VisitRecord.from_dict, records) if r]
        elif visits.last_start is not None:
            # Saved before "records" existed: at least the last visit.
            visits.records = [
                VisitRecord(
                    visits.last_start,
                    visits.last_duration or 0,
                    visits.last_weight,
                    list(visits.last_findings),
                    visits.last_waste,
                )
            ]
        return visits

    def kinds(self) -> set[str]:
        """Urination and/or defecation in the last visit."""
        return {kind for f in self.last_findings if (kind := kind_of(f))}


@dataclass(slots=True)
class UnassignedVisits:
    """Visits the device gave to no pet: no PET_POTTY_EVENT followed them.

    The device sends no event for these (seen: a 9 s visit whose cat the
    camera did match). They are found from `weightPottyPetState`: a cat on
    the scale for at least MIN_UNASSIGNED_S while the device was idle.
    """

    last_start: int | None = None  # ms since epoch
    last_duration: int | None = None  # seconds
    day: str | None = None  # local day of the count, YYYY-MM-DD
    count: int = 0
    # Start (ms) and duration (s) of the last ones, newest last: a verdict
    # that comes late, or the user, can still give them to a pet.
    recent: list[tuple[int, int]] = field(default_factory=list, compare=False)

    def add(self, start: int, duration: int, day: str) -> None:
        """Count a visit of the local day `day`."""
        if self.day is None or day > self.day:
            self.day, self.count = day, 0
        if day == self.day:
            self.count += 1
        self.recent = sorted([*self.recent, (start, duration)])[-RECENT_VISITS:]
        self.last_start, self.last_duration = self.recent[-1]

    def remove(
        self, taken: list[tuple[int, int]], day_of: Callable[[int], str]
    ) -> None:
        """Take back these visits (items of `recent`)."""
        for visit in taken:
            self.recent.remove(visit)
            if day_of(visit[0]) == self.day:
                self.count = max(0, self.count - 1)
        if taken:
            self.last_start, self.last_duration = (
                self.recent[-1] if self.recent else (None, None)
            )

    def as_dict(self) -> dict[str, Any]:
        """Serialize for storage."""
        return {
            "last_start": self.last_start,
            "last_duration": self.last_duration,
            "day": self.day,
            "count": self.count,
            "recent": [list(visit) for visit in self.recent],
        }

    @classmethod
    def from_dict(cls, data: Any) -> UnassignedVisits:
        """Restore from storage; empty if it is not usable."""
        visits = cls()
        if not isinstance(data, dict):
            return visits
        for name in ("last_start", "last_duration", "count"):
            if _int(data.get(name)):
                setattr(visits, name, data[name])
        if isinstance(day := data.get("day"), str):
            visits.day = day
        if isinstance(recent := data.get("recent"), list):
            visits.recent = pairs(recent)
        elif visits.last_start is not None:
            visits.recent = [(visits.last_start, visits.last_duration or 0)]
        return visits


def pairs(value: Any) -> list[tuple[int, int]]:
    """Pairs of numbers from storage, without anything else."""
    return [
        (item[0], item[1])
        for item in _items(value)
        if isinstance(item, list) and len(item) == 2 and all(map(_int, item))
    ]


def _int(value: Any) -> TypeIs[int]:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _number(value: Any) -> TypeIs[int | float]:
    """A finite number (JSON allows NaN and Infinity)."""
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _items(value: Any) -> list[Any]:
    """A list from a payload, empty for anything else."""
    return value if isinstance(value, list) else []


def scale_samples(payload: dict[str, Any]) -> list[tuple[int, float]]:
    """Time (ms) and net weight (g) of each value of a DEVICE_WEIGHT_EVENT.

    `content` is a series of about 15 values from `execTime` (start) to `ts`
    (sent), evenly spaced; `tareValue` is the empty drum. Only values of at
    least MIN_WEIGHT_G above the tare are returned.
    """
    first = payload.get("execTime")
    last = payload.get("ts")
    tare = payload.get("tareValue")
    values = [
        item.get("weight")
        for item in _items(payload.get("content"))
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


@dataclass(frozen=True, slots=True)
class _Series:
    """One DEVICE_WEIGHT_EVENT: its time span and tare."""

    first: int
    last: int
    tare: float
    empty: bool  # no value above MIN_WEIGHT_G


class WeightLog:
    """Recent data by time: scale series, AI weights and AI result types.

    The scale is preferred for the weight: the AI reports 0 at times while
    the scale shows the cat.
    """

    def __init__(self) -> None:
        """Start empty."""
        self._scale: deque[tuple[int, float]] = deque(maxlen=KEEP_SAMPLES)
        self._ai: deque[tuple[int, float]] = deque(maxlen=KEEP_SAMPLES)
        self._findings: deque[tuple[int, str]] = deque(maxlen=KEEP_SAMPLES)
        self._series: deque[_Series] = deque(maxlen=KEEP_SERIES)

    def add_scale(self, payload: dict[str, Any]) -> None:
        """Take a DEVICE_WEIGHT_EVENT payload."""
        samples = scale_samples(payload)
        self._scale.extend(samples)
        first = payload.get("execTime")
        last = payload.get("ts")
        tare = payload.get("tareValue")
        if _int(first) and _int(last) and _number(tare):
            self._series.append(_Series(first, last, float(tare), not samples))

    def add_detections(self, payload: dict[str, Any]) -> None:
        """Take an AI_DETECTION_EVENTS payload."""
        stamp = payload.get("ts")
        if not _int(stamp):
            return
        for result in _items(payload.get("results")):
            if not isinstance(result, dict):
                continue
            weight = result.get("obsWeight")
            if _number(weight) and weight >= MIN_WEIGHT_G:
                self._ai.append((stamp, float(weight)))
            kind = result.get("type")
            if isinstance(kind, str) and kind and kind != "cat":
                self._findings.append((stamp, kind))

    @staticmethod
    def _end(start_ms: int, duration_s: int) -> int:
        return start_ms + duration_s * 1000 + WEIGHT_SLACK_MS

    def during(self, start_ms: int, duration_s: int) -> float | None:
        """Median weight from `start_ms` to the end of the visit, without
        values too low for a cat."""
        end = self._end(start_ms, duration_s)
        for samples in (self._scale, self._ai):
            values = [
                weight
                for stamp, weight in samples
                if start_ms <= stamp <= end and weight >= MIN_PET_G
            ]
            if values:
                return round(median(values), 1)
        return None

    def findings(self, start_ms: int, duration_s: int) -> list[str]:
        """AI result types (without "cat") during the visit, in order."""
        end = self._end(start_ms, duration_s)
        seen: list[str] = []
        for stamp, kind in self._findings:
            if start_ms <= stamp <= end and kind not in seen:
                seen.append(kind)
        return seen

    def waste(self, start_ms: int, end_ms: int) -> float | None:
        """Tare after the visit minus the tare before it, in grams.

        Before: the last empty series sent before the visit started. After:
        the first empty series that started after the visit ended (the drum
        is cleaned only minutes later). None when unknown or not plausible
        (outside MIN_WASTE_G..MAX_WASTE_G).
        """
        before = [s for s in self._series if s.empty and s.last <= start_ms]
        after = [s for s in self._series if s.empty and s.first >= end_ms]
        if not before or not after:
            return None
        waste = round(after[0].tare - before[-1].tare, 1)
        return waste if MIN_WASTE_G <= waste <= MAX_WASTE_G else None


def potty_event(payload: dict[str, Any]) -> tuple[int, int, int] | None:
    """Pet ID, start (ms) and duration (s) of a PET_POTTY_EVENT payload."""
    pet_id = payload.get("petId")
    start = payload.get("startTime")
    duration = payload.get("duration")
    if not (_int(pet_id) and pet_id > 0 and _int(start)):
        return None
    return pet_id, start, duration if _int(duration) else 0
