"""The scale and radar of a fountain (WATER_CAP_EVENT).

Pure Python, no Home Assistant imports.

The Dockstream 2 Cordless (PLWF116, firmware 0.3.29 and 0.3.62) samples its
scale once a second and sends the samples in batches:

    {"cmd": "WATER_CAP_EVENT", "batchIndex": 0, "totalBatches": 2,
     "content": [{"weightPercent": 60, "weight": 1881,
                  "radarDetected": false, "ts": 1797444015000}, ...]}

- On mains power about every 48 s: 45 samples, then a second batch with the
  rest. On battery only after the radar saw something: 45 samples from then.
- `weight` is grams on the scale, the container included. With the container
  lifted it reads 0 and `weightPercent` 10; firmware 0.3.62 sends that at
  once, as a batch of one sample.
- `weightPercent` is a coarse level of the weight in steps of 10 out of
  3000 g (docs/protocol-fountain.md).
- The first batch after a restart can hold older samples kept from before.

There is no drink event. Water used is counted here from the scale: every
drop between two steady readings (a few seconds without change). A rise is
a refill, a lifted container starts anew, pressing on it never gets steady,
a drop of more than MAX_STEP_G at once was taken out by hand. Evaporation
counts too, so do small amounts taken out by hand.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

# Weight the scale reports with the container lifted.
REMOVED_WEIGHT_G = 0
# A steady reading: this many samples in a row within STEADY_SPAN_G.
STEADY_SAMPLES = 5
STEADY_SPAN_G = 2
# Changes between steady readings smaller than this are scale noise.
MIN_STEP_G = 3
# A larger drop at once is water taken out by hand (a cup, emptying); a cat
# drinks less in one go. Not counted.
MAX_STEP_G = 100
# Below this the container is off the scale (it weighs about 630 g empty;
# lifted, the scale read 0, once 1).
NO_CONTAINER_G = 300
# Daily totals kept for the average.
HISTORY_DAYS = 7


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


@dataclass
class WaterScale:
    """The newest scale sample and when the radar last saw something."""

    weight: int | None = None  # grams, container included
    percent: int | None = None
    sample_ts: int | None = None  # ms since the epoch
    last_presence: int | None = None  # ms since the epoch
    # Water used: the last steady weight, the day counted and its total,
    # and the totals of the days before (YYYY-MM-DD -> grams).
    baseline: int | None = None
    day: str | None = None
    used: int = 0
    history: dict[str, int] = field(default_factory=dict)
    # The first day counted: only part of it, so not in the average.
    started: str | None = None
    _recent: list[int] = field(default_factory=list, repr=False, compare=False)

    @property
    def container_removed(self) -> bool | None:
        """True while the container is off the scale, None while unknown."""
        if self.weight is None:
            return None
        return self.weight <= REMOVED_WEIGHT_G

    def used_on(self, today: str) -> int:
        """Grams used on `today` (0 before the first steady reading)."""
        return self.used if self.day == today else 0

    def daily_totals(self, today: str) -> dict[str, int]:
        """Totals of the days before `today`, newest HISTORY_DAYS."""
        totals = dict(self.history)
        if self.day is not None and self.day != today:
            totals[self.day] = self.used
        days = sorted(day for day in totals if day < today and day != self.started)[
            -HISTORY_DAYS:
        ]
        return {day: totals[day] for day in days}

    def _steady(self, weight: int, day: str) -> None:
        if self.started is None:
            self.started = day
        if day != self.day:
            if self.day is not None:
                self.history[self.day] = self.used
                for old in sorted(self.history)[:-HISTORY_DAYS]:
                    del self.history[old]
            self.day = day
            self.used = 0
        if self.baseline is None:
            self.baseline = weight
            return
        step = self.baseline - weight
        if MIN_STEP_G <= step <= MAX_STEP_G:
            self.used += step
            self.baseline = weight
        elif step > MAX_STEP_G:
            # Taken out by hand: nothing drunk.
            self.baseline = weight
        elif step <= -MIN_STEP_G:
            # Refilled (or the scale settled higher): nothing used.
            self.baseline = weight

    def _count(self, weight: int, day: str) -> None:
        if weight < NO_CONTAINER_G:
            # Lifted: whatever comes back (refilled, cleaned) starts anew.
            self.baseline = None
            self._recent.clear()
            return
        self._recent.append(weight)
        del self._recent[:-STEADY_SAMPLES]
        if (
            len(self._recent) == STEADY_SAMPLES
            and max(self._recent) - min(self._recent) <= STEADY_SPAN_G
        ):
            self._steady(weight, day)

    def add(self, content: Any, day_of: Callable[[int], str] | None = None) -> None:
        """Take a batch of samples. Older samples than the newest one kept
        do not replace it (a batch kept from before a restart). With
        `day_of` (local day of a time in ms), water used is counted."""
        if not isinstance(content, list):
            return
        for sample in content:
            if not isinstance(sample, dict):
                continue
            ts = _int(sample.get("ts"))
            if ts is None or ts <= 0:
                continue
            if sample.get("radarDetected") is True and (
                self.last_presence is None or ts > self.last_presence
            ):
                self.last_presence = ts
            weight = _int(sample.get("weight"))
            if weight is None or (self.sample_ts is not None and ts < self.sample_ts):
                continue
            self.weight = weight
            self.percent = _int(sample.get("weightPercent"))
            self.sample_ts = ts
            if day_of is not None:
                self._count(weight, day_of(ts))

    def as_dict(self) -> dict[str, Any]:
        """Serialize for storage."""
        return {
            "weight": self.weight,
            "percent": self.percent,
            "sample_ts": self.sample_ts,
            "last_presence": self.last_presence,
            "baseline": self.baseline,
            "day": self.day,
            "used": self.used,
            "history": dict(self.history),
            "started": self.started,
        }

    @classmethod
    def from_dict(cls, data: Any) -> WaterScale:
        """Restore from storage; broken data gives an empty scale."""
        if not isinstance(data, dict):
            return cls()
        history = data.get("history")
        if not isinstance(history, dict):
            history = {}
        return cls(
            weight=_int(data.get("weight")),
            percent=_int(data.get("percent")),
            sample_ts=_int(data.get("sample_ts")),
            last_presence=_int(data.get("last_presence")),
            baseline=_int(data.get("baseline")),
            day=data.get("day") if isinstance(data.get("day"), str) else None,
            started=data.get("started")
            if isinstance(data.get("started"), str)
            else None,
            used=_int(data.get("used")) or 0,
            history={
                day: grams
                for day, grams in history.items()
                if isinstance(day, str) and isinstance(grams, int)
            },
        )
