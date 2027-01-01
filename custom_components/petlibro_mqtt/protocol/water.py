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

What was drunk is told apart by the radar: the steady weight before a visit
minus the one after it. What the scale loses otherwise evaporated (or was a
sip too small for the scale), except larger amounts
during a visit: handling. The running pump does not move the scale.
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
# Daily totals kept.
HISTORY_DAYS = 7
# A visit ends with the first steady reading this long after the radar last
# saw something. On battery the samples stop 45 s after it did.
VISIT_SETTLE_MS = 30_000
# The weight before a visit is taken from a steady reading at most this old;
# without one, the first steady reading of the visit stands for it.
BEFORE_MAX_AGE_MS = 5 * 60_000
# Less than this after the last drink, the cat is still at it: one drink.
SAME_DRINK_MS = 2 * 60_000


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


# Lost during a visit without being drunk: up to this it had evaporated since
# the last step counted, more is someone filling or cleaning the fountain.
MAX_DRIFT_G = 5


@dataclass
class _RadarVisit:
    """Something in front of the radar, and the steady weights around it."""

    last: int  # ms, when the radar last saw it
    before: int | None
    used: int  # the day's total when it came
    after: int | None = None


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
    # Of `used`: drunk during visits, in how many drinks, and the rest.
    drunk: int = 0
    drinks: int = 0
    evaporated: int = 0
    handled: int = 0  # neither: filling, cleaning
    last_drink: int | None = None  # ms since the epoch
    last_drink_amount: int | None = None  # grams
    _recent: list[int] = field(default_factory=list, repr=False, compare=False)
    _visit: _RadarVisit | None = field(default=None, repr=False, compare=False)
    # The newest steady reading: time (ms) and weight.
    _still: tuple[int, int] | None = field(default=None, repr=False, compare=False)

    @property
    def container_removed(self) -> bool | None:
        """True while the container is off the scale, None while unknown."""
        if self.weight is None:
            return None
        return self.weight <= REMOVED_WEIGHT_G

    def used_on(self, today: str) -> int:
        """Grams used on `today` (0 before the first steady reading)."""
        return self.used if self.day == today else 0

    def drunk_on(self, today: str) -> int:
        """Grams drunk on `today`."""
        return self.drunk if self.day == today else 0

    def drinks_on(self, today: str) -> int:
        """Drinks on `today`."""
        return self.drinks if self.day == today else 0

    def evaporated_on(self, today: str) -> int:
        """Grams used on `today` that nobody drank."""
        return self.evaporated if self.day == today else 0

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
            self.used = self.drunk = 0
            self.drinks = self.evaporated = self.handled = 0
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

    def _end_visit(self) -> None:
        """Count what the scale lost during the visit as drunk."""
        visit, self._visit = self._visit, None
        if visit is None or visit.before is None or visit.after is None:
            return
        amount = visit.before - visit.after
        drank = MIN_STEP_G <= amount <= MAX_STEP_G
        other = self.used - visit.used - (amount if drank else 0)
        if other > MAX_DRIFT_G:
            self.handled += other
        if not drank:
            return
        self.drunk += amount
        if (
            self.last_drink is not None
            and self.last_drink_amount is not None
            and 0 <= visit.last - self.last_drink < SAME_DRINK_MS
            and self.drinks
        ):
            self.last_drink_amount += amount
        else:
            self.drinks += 1
            self.last_drink_amount = amount
        self.last_drink = visit.last

    def _seen(self, ts: int) -> None:
        """The radar saw something: a new visit, or the one under way."""
        if self._visit is not None and ts - self._visit.last > VISIT_SETTLE_MS:
            # On battery the samples stopped before the last one ended.
            self._end_visit()
        if self._visit is None:
            before = None
            if self._still is not None and ts - self._still[0] <= BEFORE_MAX_AGE_MS:
                before = self._still[1]
            self._visit = _RadarVisit(ts, before, self.used)
        self._visit.last = ts

    def _count(self, weight: int, day: str, ts: int, radar: bool) -> None:
        if radar:
            self._seen(ts)
        if weight < NO_CONTAINER_G:
            # Lifted: whatever comes back (refilled, cleaned) starts anew.
            self.baseline = None
            self._recent.clear()
            self._visit = self._still = None
            return
        self._recent.append(weight)
        del self._recent[:-STEADY_SAMPLES]
        if (
            len(self._recent) == STEADY_SAMPLES
            and max(self._recent) - min(self._recent) <= STEADY_SPAN_G
        ):
            self._steady(weight, day)
            still = sorted(self._recent)[STEADY_SAMPLES // 2]
            self._still = (ts, still)
            if (visit := self._visit) is not None:
                if visit.before is None:
                    visit.before = still
                visit.after = still
                if ts - visit.last >= VISIT_SETTLE_MS:
                    self._end_visit()
            if self._visit is None:
                rest = self.used - self.drunk - self.handled
                self.evaporated = max(self.evaporated, rest)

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
            radar = sample.get("radarDetected") is True
            if radar and (self.last_presence is None or ts > self.last_presence):
                self.last_presence = ts
            weight = _int(sample.get("weight"))
            if weight is None or (self.sample_ts is not None and ts < self.sample_ts):
                continue
            self.weight = weight
            self.percent = _int(sample.get("weightPercent"))
            self.sample_ts = ts
            if day_of is not None:
                self._count(weight, day_of(ts), ts, radar)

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
            "drunk": self.drunk,
            "drinks": self.drinks,
            "evaporated": self.evaporated,
            "handled": self.handled,
            "last_drink": self.last_drink,
            "last_drink_amount": self.last_drink_amount,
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
            drunk=_int(data.get("drunk")) or 0,
            drinks=_int(data.get("drinks")) or 0,
            evaporated=_int(data.get("evaporated")) or 0,
            # Saved before drinking was told apart: what was used so far that
            # day is neither.
            handled=_int(data.get("handled" if "drunk" in data else "used")) or 0,
            last_drink=_int(data.get("last_drink")),
            last_drink_amount=_int(data.get("last_drink_amount")),
            history={
                day: grams
                for day, grams in history.items()
                if isinstance(day, str) and isinstance(grams, int)
            },
        )
