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
- `weightPercent` stayed at one value with water in it (60 here, 70 for
  another owner): it is not a fill level.
- The first batch after a restart can hold older samples kept from before.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Weight the scale reports with the container lifted.
REMOVED_WEIGHT_G = 0


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


@dataclass
class WaterScale:
    """The newest scale sample and when the radar last saw something."""

    weight: int | None = None  # grams, container included
    percent: int | None = None
    sample_ts: int | None = None  # ms since the epoch
    last_presence: int | None = None  # ms since the epoch

    @property
    def container_removed(self) -> bool | None:
        """True while the container is off the scale, None while unknown."""
        if self.weight is None:
            return None
        return self.weight <= REMOVED_WEIGHT_G

    def add(self, content: Any) -> None:
        """Take a batch of samples. Older samples than the newest one kept
        do not replace it (a batch kept from before a restart)."""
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

    def as_dict(self) -> dict[str, Any]:
        """Serialize for storage."""
        return {
            "weight": self.weight,
            "percent": self.percent,
            "sample_ts": self.sample_ts,
            "last_presence": self.last_presence,
        }

    @classmethod
    def from_dict(cls, data: Any) -> WaterScale:
        """Restore from storage; broken data gives an empty scale."""
        if not isinstance(data, dict):
            return cls()
        return cls(
            weight=_int(data.get("weight")),
            percent=_int(data.get("percent")),
            sample_ts=_int(data.get("sample_ts")),
            last_presence=_int(data.get("last_presence")),
        )
