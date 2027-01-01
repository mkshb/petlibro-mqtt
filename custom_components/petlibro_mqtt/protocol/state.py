"""Device state built from the messages a device publishes.

Pure Python, no Home Assistant imports.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
import time
from typing import Any

from .commands import STOP_PREFIX
from .messages import Direction, Message
from .pets import Pet
from .visits import (
    LATE_WEIGHT_MS,
    MIN_UNASSIGNED_S,
    POTTY_MATCH_MS,
    PetVisits,
    UnassignedVisits,
    VisitRecord,
    WeightLog,
    pairs,
    potty_event,
)
from .water import WaterScale

# Visits the user gave to a pet, remembered against late verdicts.
KEEP_ASSIGNED = 32

# Keys every payload carries. They are not device attributes.
META_KEYS = frozenset({"cmd", "ts", "msgId", "seq", "code", "msg", "linkId"})

# An ATTR_PUSH_EVENT with at least this many attributes is a full snapshot
# (about 120 fields). Incremental pushes carry one to five fields.
FULL_PUSH_MIN_KEYS = 50

# After a reconnect the device first sends new messages, then the ones it
# queued while disconnected (2026-12-14: full snapshots 7 s older than the
# one before them). `seq` counts in sending order, `ts` is when a message
# was made. So a field takes a value only if its `ts` is not older than the
# value it has. A step back of more than this is taken as a corrected clock,
# not as an old message: the times start over.
CLOCK_JUMP_MS = 24 * 3600 * 1000

EXEC_NORMAL = "NORMAL"
EXEC_RUNNING = "EXEC"
EXEC_PAUSED = "PAUSED"
EXEC_ENDING = "ENDING"

ACTION_CLEAN = "CLEAN"

# The device pauses itself for about 0.1-0.2 s at the start of every clean and
# when the drum motor current check trips. After a STOP_* it ends the
# operation and, about 0.4 s later, starts a return-to-home phase
# (deviceExecState ENDING) that ends about 20 s later. `stable_activity`
# hides pauses and idle gaps shorter than this.
GRACE_SECONDS = 2.0

# execStep values. Firmware 1.0.21 sends the EXECUTE_ prefix; the short forms
# are accepted too. EXECUTE_PROGRESS_REVERSE (drum turns back) keeps the
# exec state the event carries.
STEPS_RUNNING = frozenset({"EXECUTE_START", "EXECUTE_RESUME", "RESUME"})
STEPS_PAUSED = frozenset({"EXECUTE_SUSPEND", "SUSPEND"})


_UNSET = object()


class Activity(StrEnum):
    """What the device is doing, derived from exec state and action."""

    IDLE = "idle"
    CLEANING = "cleaning"
    LEVELING = "leveling"
    EMPTYING = "emptying"
    PAUSED = "paused"
    STOPPING = "stopping"  # after a STOP_*: the drum returns to its home
    WORKING = "working"  # an action we do not know


_ACTION_ACTIVITY = {
    "CLEAN": Activity.CLEANING,
    "LEVELING": Activity.LEVELING,
    "EMPTY": Activity.EMPTYING,
}


@dataclass
class DeviceState:
    """Merged state of one device."""

    attributes: dict[str, Any] = field(default_factory=dict)
    # Keys of the last full snapshot. A key that a new snapshot no longer
    # carries is removed (for example `deviceAction` when the device is idle).
    # Keys that only arrive incrementally are kept.
    full_keys: set[str] = field(default_factory=set)
    firmware: str | None = None
    hardware: str | None = None
    # TUTK UID of the device's camera, from DEVICE_START_EVENT (boot only).
    camera_uid: str | None = None
    rssi: int | None = None
    # The last boot (DEVICE_START_EVENT): when, and why (restartReason, e.g.
    # "powerCycle" when the fountain was taken off its dock).
    last_start: int | None = None  # ms since epoch
    restart_reason: str | None = None
    low_litter: bool | None = None
    last_action: str | None = None
    last_action_end: int | None = None  # ms since epoch
    last_clean: int | None = None  # ms since epoch
    # Pets bound to the device, from the cloud's PET_PROFILE_SERVICE. None
    # until the first list was seen.
    pets: tuple[Pet, ...] | None = None
    # Visits per pet ID, from PET_POTTY_EVENT.
    visits: dict[int, PetVisits] = field(default_factory=dict)
    # Visits the device gave to no pet (no PET_POTTY_EVENT).
    unassigned: UnassignedVisits = field(default_factory=UnassignedVisits)
    # Scale and radar of a fountain, from WATER_CAP_EVENT.
    water: WaterScale = field(default_factory=WaterScale)
    # Seconds clock for the pause grace period. Not part of the state.
    clock: Callable[[], float] = field(
        default=time.monotonic, repr=False, compare=False
    )
    # Local day (YYYY-MM-DD) of a time in ms, for "visits today". The
    # integration sets Home Assistant's time zone; UTC otherwise.
    day_of: Callable[[int], str] = field(
        default=lambda ms: time.strftime("%Y-%m-%d", time.gmtime(ms / 1000)),
        repr=False,
        compare=False,
    )
    # Seconds since the epoch, for "today". Not part of the state.
    wall_clock: Callable[[], float] = field(
        default=time.time, repr=False, compare=False
    )
    _weights: WeightLog = field(default_factory=WeightLog, repr=False, compare=False)
    # The last visit (pet ID, start ms, duration s), for weights that come late.
    _last_visit: tuple[int, int, int] | None = field(
        default=None, repr=False, compare=False
    )
    # A cat on the scale (weightPottyPetState): since when (ms), and whether
    # the device was working then.
    _presence: tuple[int, bool] | None = field(default=None, repr=False, compare=False)
    # Start times (ms) of the last PET_POTTY_EVENTs.
    _potty_starts: deque[int] = field(
        default_factory=lambda: deque(maxlen=8), repr=False, compare=False
    )
    # Times (first, last ms) whose visits the user gave to a pet or to none.
    _assigned: list[tuple[int, int]] = field(
        default_factory=list, repr=False, compare=False
    )
    # Device time (ms) of each field's value, to keep newer values against
    # messages that come late. Not saved: after a restart all values may be
    # replaced.
    _field_ts: dict[str, int] = field(default_factory=dict, repr=False, compare=False)
    # A start event arrived and no heartbeat since: the same boot.
    _booting: bool = field(default=False, repr=False, compare=False)
    _paused_since: float | None = field(default=None, repr=False, compare=False)
    # Set when an operation was stopped mid-run, until the grace period ends.
    _stopped_at: float | None = field(default=None, repr=False, compare=False)
    # A STOP_* was sent for the running operation.
    _stop_requested: bool = field(default=False, repr=False, compare=False)
    # When the last run ended, and last_clean before that end set it.
    _finished_at: float | None = field(default=None, repr=False, compare=False)
    _clean_before: Any = field(default=_UNSET, repr=False, compare=False)

    @property
    def has_snapshot(self) -> bool:
        """True once a full attribute snapshot was received."""
        return bool(self.full_keys)

    @property
    def activity(self) -> Activity | None:
        """Current activity, None while unknown."""
        exec_state = self.attributes.get("deviceExecState")
        if exec_state is None:
            return None
        if exec_state == EXEC_NORMAL:
            return Activity.IDLE
        if exec_state == EXEC_PAUSED:
            return Activity.PAUSED
        if exec_state == EXEC_ENDING:
            return Activity.STOPPING
        action = self.attributes.get("deviceAction")
        if not isinstance(action, str):
            return Activity.WORKING
        return _ACTION_ACTIVITY.get(action, Activity.WORKING)

    def stable_activity(self) -> Activity | None:
        """Activity without the device's short transitions.

        For GRACE_SECONDS a fresh pause is shown as the running operation,
        and the idle gap after a stop as STOPPING.
        """
        activity = self.activity
        if self.grace_remaining() is None:
            return activity
        if activity is Activity.PAUSED:
            return _ACTION_ACTIVITY.get(
                self.attributes.get("deviceAction", ""), Activity.WORKING
            )
        return Activity.STOPPING

    def grace_remaining(self) -> float | None:
        """Seconds until a hidden transition is shown, None if there is none."""
        activity = self.activity
        if activity is Activity.PAUSED and self._paused_since is not None:
            since = self._paused_since
        elif activity is Activity.IDLE and self._stopped_at is not None:
            since = self._stopped_at
        else:
            return None
        remaining = GRACE_SECONDS - (self.clock() - since)
        return remaining if remaining > 0 else None

    def start_blocker(self) -> str | None:
        """Why an action should not start now, None if nothing speaks against it.

        Only what the device reports itself: an operation that runs (or is
        paused or returning), the cat on the scale (`weightPottyPetState`,
        "Cat inside"), the waste bin out (`rubbishInplaceState`; the device
        then refuses every start, leveling too, with code 2056). The device
        keeps its own safety checks; this does not replace them. "Cat inside"
        comes only as a change, not in the full state: unknown does not block.
        """
        activity = self.stable_activity()
        if activity is None:
            return "state_unknown"
        if activity is not Activity.IDLE:
            return "operation_running"
        if self.attributes.get("weightPottyPetState") is True:
            return "cat_inside"
        if self.attributes.get("rubbishInplaceState") is False:
            return "waste_bin_missing"
        return None

    def get_field(self, path: str) -> Any:
        """Value of a field; a dotted path reads nested objects (petAlgo.x)."""
        value: Any = self.attributes
        for part in path.split("."):
            if not isinstance(value, dict):
                return None
            value = value.get(part)
        return value

    def apply_settings(self, fields: dict[str, Any]) -> None:
        """Take over settings the device has accepted (ATTR_SET_SERVICE).

        Nested objects are merged, as the device does with petAlgo.
        """
        _deep_merge(self.attributes, fields)
        # Accepted now: a push made before the change must not undo it.
        self._took(fields, int(self.wall_clock() * 1000))

    def note_stop_requested(self) -> None:
        """A STOP_* is about to be sent for the running operation."""
        self._stop_requested = True

    def clear_stop_request(self) -> None:
        """The STOP_* failed (refused, no answer): the operation runs on and
        its end is a normal one. If the device stopped anyway, its
        EXECUTE_END STOP_<action> still says so."""
        self._stop_requested = False

    @property
    def is_running(self) -> bool:
        """True while an operation is in progress or paused."""
        return self.attributes.get("deviceExecState") in (
            EXEC_RUNNING,
            EXEC_PAUSED,
            EXEC_ENDING,
        )

    def apply(self, message: Message) -> bool:
        """Apply a message the device published. Return True if state changed."""
        if message.topic.direction is not Direction.DEVICE:
            return False
        before = self._fingerprint()
        payload = message.payload
        match message.cmd:
            case "ATTR_PUSH_EVENT":
                self._apply_push(payload)
            case "ATTR_GET_SERVICE":
                # The fountain answers the state request on event/post with
                # the state itself; the Luma answers with ATTR_PUSH_EVENT.
                self._apply_push(payload)
            case "DEVICE_EXECUTE_EVENT":
                self._apply_execute(payload)
            case "DEVICE_START_EVENT":
                # A new boot: its messages count, whatever came before.
                self._field_ts.clear()
                self.firmware = _str_or(payload.get("softwareVersion"), self.firmware)
                self.hardware = _str_or(payload.get("hardwareVersion"), self.hardware)
                uid = payload.get("uuid")
                if isinstance(uid, str) and len(uid) == 20 and uid.isalnum():
                    self.camera_uid = uid
                self._apply_start(payload)
            case "HEARTBEAT":
                self._booting = False
                if isinstance(payload.get("rssi"), int):
                    self.rssi = payload["rssi"]
            case "LOW_LITTER_STATE":
                if isinstance(payload.get("currentState"), bool):
                    self.low_litter = payload["currentState"]
            case "AI_DETECTION_EVENTS":
                if isinstance(payload.get("lowLitterStatus"), bool):
                    self.low_litter = payload["lowLitterStatus"]
                self._weights.add_detections(payload)
                self._update_late(payload)
            case "PET_POTTY_EVENT":
                self._apply_visit(payload)
            case "DEVICE_WEIGHT_EVENT":
                self._weights.add_scale(payload)
                self._update_late(payload)
            case "WATER_CAP_EVENT":
                self.water.add(payload.get("content"), self.day_of)
        activity = self.activity
        if activity is Activity.PAUSED:
            if self._paused_since is None:
                self._paused_since = self.clock()
        else:
            self._paused_since = None
        if activity is not Activity.IDLE:
            self._stopped_at = None
        return self._fingerprint() != before

    def _apply_visit(self, payload: dict[str, Any]) -> None:
        if (event := potty_event(payload)) is None:
            return
        pet_id, start, duration = event
        self._potty_starts.append(start)
        if any(first <= start <= last for first, last in self._assigned):
            return  # the user said whose visit it was
        # The device's verdict came after all: not unassigned.
        self.unassigned.remove(
            [
                (begin, seconds)
                for begin, seconds in self.unassigned.recent
                if begin - POTTY_MATCH_MS
                <= start
                <= begin + seconds * 1000 + POTTY_MATCH_MS
            ],
            self.day_of,
        )
        visits = self.visits.setdefault(pet_id, PetVisits())
        if visits.counted(start):
            return  # the same visit again
        visits.remember(start)
        visits.add(VisitRecord(start, duration), self.day_of(start))
        if visits.last_start != start:
            return  # a late one: not the last visit
        self._last_visit = (pet_id, start, duration)
        self._refresh_last_visit()

    def _track_presence(self, present: Any, sent: Any) -> None:
        """Count a visit without PET_POTTY_EVENT when the cat left the scale."""
        if not isinstance(present, bool) or not isinstance(sent, int):
            return
        if present:
            if self._presence is None:
                self._presence = (sent, self.is_running)
            return
        if self._presence is None:
            return
        start, busy = self._presence
        self._presence = None
        duration = round((sent - start) / 1000)
        if busy or self.is_running or duration < MIN_UNASSIGNED_S:
            return
        if any(
            start - POTTY_MATCH_MS <= potty <= sent + POTTY_MATCH_MS
            for potty in self._potty_starts
        ):
            return
        self.unassigned.add(start, duration, self.day_of(start))

    def assign_visit(
        self, pet_id: int | None, first: int, last: int, visit: VisitRecord | None
    ) -> None:
        """Give what happened from `first` to `last` (ms) to a pet, or to none.

        The user's word against the device's: visits counted in that time
        move to the pet, and a verdict that still comes is ignored. `visit`
        counts when none was counted yet; None if there may not have been one.
        """
        moved = [
            record
            for visits in self.visits.values()
            for record in visits.remove(first, last, self.day_of)
        ]
        taken = [v for v in self.unassigned.recent if first <= v[0] <= last]
        self.unassigned.remove(taken, self.day_of)
        if not moved:
            if visit is not None:
                moved = [visit]
            elif taken:
                moved = [VisitRecord(*taken[0])]
        self._assigned = [w for w in self._assigned if w != (first, last)]
        self._assigned = [*self._assigned, (first, last)][-KEEP_ASSIGNED:]
        for record in moved:
            day = self.day_of(record.start)
            if pet_id is not None:
                self.visits.setdefault(pet_id, PetVisits()).add(record, day)
            elif record.duration >= MIN_UNASSIGNED_S:
                self.unassigned.add(record.start, record.duration, day)
        if self._last_visit and first <= self._last_visit[1] <= last:
            # Its weight and findings may still come.
            _, start, duration = self._last_visit
            self._last_visit = (pet_id, start, duration) if pet_id else None

    def unassigned_today(self) -> int:
        """Visits today (local day) that the device gave to no pet."""
        if self.unassigned.day != self.day_of(int(self.wall_clock() * 1000)):
            return 0
        return self.unassigned.count

    def _update_late(self, payload: dict[str, Any]) -> None:
        """Data of a visit that comes after PET_POTTY_EVENT.

        The scale's last series and the tare after the visit come later; an
        AI result can arrive in the same millisecond as the event.
        """
        if self._last_visit is None:
            return
        _, start, duration = self._last_visit
        sent = payload.get("ts")
        if not isinstance(sent, int) or sent > start + duration * 1000 + LATE_WEIGHT_MS:
            self._last_visit = None
            return
        self._refresh_last_visit()

    def _refresh_last_visit(self) -> None:
        """Weight, findings and waste of the last visit, from the log."""
        assert self._last_visit is not None
        pet_id, start, duration = self._last_visit
        visits = self.visits.get(pet_id)
        if visits is None or visits.last_start != start:
            return
        visits.last_weight = self._weights.during(start, duration)
        visits.last_waste = self._weights.waste(start, start + duration * 1000)
        before = visits.kinds()
        visits.last_findings = self._weights.findings(start, duration)
        after = visits.kinds()
        for record in visits.records:
            if record.start == start:
                record.weight = visits.last_weight
                record.waste = visits.last_waste
                record.findings = list(visits.last_findings)
        # The counts of the day follow late findings of this visit.
        visits.count_kinds(before - after, -1)
        visits.count_kinds(after - before, 1)

    def waste_between(self, start_ms: int, end_ms: int) -> float | None:
        """Grams left in the drum by a visit (tare after minus before)."""
        return self._weights.waste(start_ms, end_ms)

    def visits_today(self, pet_id: int, what: str = "count") -> int:
        """Visits of the pet today (local day); or "urinations"/"defecations"."""
        visits = self.visits.get(pet_id)
        if visits is None or visits.day != self.day_of(int(self.wall_clock() * 1000)):
            return 0
        return int(getattr(visits, what))

    def _sent_at(self, payload: dict[str, Any]) -> int | None:
        """The message's device time (ms), None if it has none.

        A step back by more than CLOCK_JUMP_MS starts the field times over.
        """
        sent = payload.get("ts")
        if not isinstance(sent, int) or isinstance(sent, bool) or sent <= 0:
            return None
        if self._field_ts and sent < max(self._field_ts.values()) - CLOCK_JUMP_MS:
            self._field_ts.clear()
        return sent

    def _newer(self, key: str, sent: int | None) -> bool:
        """True if a value sent at `sent` may replace the field's value."""
        return sent is None or self._field_ts.get(key, 0) <= sent

    def _took(self, keys: Any, sent: int | None) -> None:
        if sent is not None:
            for key in keys:
                self._field_ts[key] = sent

    def _apply_push(self, payload: dict[str, Any]) -> None:
        sent = self._sent_at(payload)
        everything = {k: v for k, v in payload.items() if k not in META_KEYS}
        full = len(everything) >= FULL_PUSH_MIN_KEYS
        # Only fields that are not newer already: a late (queued) message
        # must not turn back what a newer one said.
        attrs = {k: v for k, v in everything.items() if self._newer(k, sent)}
        if full and len(attrs) == len(everything):
            for key in self.full_keys - attrs.keys():
                self.attributes.pop(key, None)
            self.full_keys = set(attrs)
        # The device signals the end of CLEAN and EMPTY by resetting the
        # clean-up point to 0. It does not push `deviceExecState` incrementally.
        finished = not full and attrs.get("cleanUpPoint") == 0 and self.is_running
        self.attributes.update(attrs)
        self._took(attrs, sent)
        if "weightPottyPetState" in attrs and not full:
            self._track_presence(attrs["weightPottyPetState"], payload.get("ts"))
        if finished:
            self._finish(self.attributes.get("deviceAction"), payload.get("ts"))

    def _apply_execute(self, payload: dict[str, Any]) -> None:
        sent = self._sent_at(payload)
        if not self._newer("deviceExecState", sent):
            return  # an old event, sent late: the operation moved on
        self._took(("deviceExecState", "deviceAction"), sent)
        step = payload.get("execStep")
        if not isinstance(step, str):
            step = None
        raw_action = payload.get("action")
        action = payload.get("deviceAction") or raw_action
        stop = isinstance(raw_action, str) and raw_action.startswith(STOP_PREFIX)
        if step == "EXECUTE_END":
            self._finish(
                raw_action if stop else action,
                payload.get("execTime") or payload.get("ts"),
            )
            return
        # The event's own exec state is the best source: the return phase
        # after a STOP_* starts with EXECUTE_START and ENDING.
        exec_state = payload.get("deviceExecState")
        if not isinstance(exec_state, str):
            if step in STEPS_RUNNING:
                exec_state = EXEC_RUNNING
            elif step in STEPS_PAUSED:
                exec_state = EXEC_PAUSED
        if (
            exec_state == EXEC_RUNNING
            and self.attributes.get("deviceExecState") in (None, EXEC_NORMAL)
            and not stop
        ):
            # A new operation from idle: a stop asked for an earlier one is
            # not meant for it.
            self._stop_requested = False
        if isinstance(exec_state, str):
            self.attributes["deviceExecState"] = exec_state
        if isinstance(action, str):
            self.attributes["deviceAction"] = action

    def _finish(self, action: Any, at_ms: Any) -> None:
        """An operation ended (EXECUTE_END or cleanUpPoint 0).

        Three cases were observed:
        - normal end: cleanUpPoint 0, then EXECUTE_END <action>;
        - stopped from HA: same, then a return-to-home phase (ENDING) that
          ends with cleanUpPoint 0 and EXECUTE_END STOP_<action>;
        - stopped from the app: like the HA case, but only the EXECUTE_END
          STOP_<action> 25 ms after cleanUpPoint 0 tells that it was stopped.
        """
        previous = self.attributes.get("deviceExecState")
        now = self.clock()
        is_stop = isinstance(action, str) and action.startswith(STOP_PREFIX)
        self.attributes["deviceExecState"] = EXEC_NORMAL
        self.attributes.pop("deviceAction", None)
        if previous in (EXEC_RUNNING, EXEC_PAUSED):
            self._finished_at = now
            self._clean_before = _UNSET
            if self._stop_requested or is_stop:
                self._stopped_at = now
            elif action == ACTION_CLEAN and isinstance(at_ms, int):
                self._clean_before = self.last_clean
                self.last_clean = at_ms
            self._stop_requested = False
        elif (
            is_stop
            and self._stopped_at is None
            and self._finished_at is not None
            and now - self._finished_at < GRACE_SECONDS
        ):
            # Stopped from the app: the run ended a moment ago without us
            # knowing that it was stopped.
            self._stopped_at = self._finished_at
            if self._clean_before is not _UNSET:
                self.last_clean = self._clean_before
                self._clean_before = _UNSET
        if isinstance(action, str):
            self.last_action = action
        if isinstance(at_ms, int):
            self.last_action_end = at_ms

    def _apply_start(self, payload: dict[str, Any]) -> None:
        """Note the boot, at the time it arrived: the first event's own ts can
        be minutes off, before the device's clock is set.

        Firmware 0.3.62 of the fountain sends two start events per boot
        ("powerCycle:0x80000", then "other:0x80000"), both before the first
        heartbeat: the first one's reason counts.
        """
        if self._booting:
            return
        self._booting = True
        self.last_start = int(self.wall_clock() * 1000)
        reason = payload.get("restartReason")
        self.restart_reason = reason if isinstance(reason, str) else None

    def _fingerprint(self) -> tuple[Any, ...]:
        return (
            repr(sorted(self.attributes.items())),
            self.firmware,
            self.hardware,
            self.camera_uid,
            self.rssi,
            self.last_start,
            self.restart_reason,
            self.low_litter,
            self.last_action,
            self.last_action_end,
            self.last_clean,
            repr({pet: v.as_dict() for pet, v in sorted(self.visits.items())}),
            repr(self.unassigned.as_dict()),
            repr(self.water.as_dict()),
        )

    def as_dict(self) -> dict[str, Any]:
        """Serialize for storage."""
        return {
            "attributes": self.attributes,
            "full_keys": sorted(self.full_keys),
            "firmware": self.firmware,
            "hardware": self.hardware,
            "camera_uid": self.camera_uid,
            "last_start": self.last_start,
            "restart_reason": self.restart_reason,
            "low_litter": self.low_litter,
            "last_action": self.last_action,
            "last_action_end": self.last_action_end,
            "last_clean": self.last_clean,
            "pets": None if self.pets is None else [pet.as_dict() for pet in self.pets],
            "visits": {str(pet): v.as_dict() for pet, v in self.visits.items()},
            "unassigned": self.unassigned.as_dict(),
            "assigned": [list(window) for window in self._assigned],
            "water": self.water.as_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DeviceState:
        """Restore from storage. Unknown or broken data gives an empty state."""
        attributes = data.get("attributes")
        full_keys = data.get("full_keys")
        state = cls(
            attributes=dict(attributes) if isinstance(attributes, dict) else {},
            full_keys=set(full_keys) if isinstance(full_keys, list) else set(),
            firmware=data.get("firmware"),
            hardware=data.get("hardware"),
            camera_uid=data.get("camera_uid"),
            last_start=_int_or_none(data.get("last_start")),
            restart_reason=data.get("restart_reason")
            if isinstance(data.get("restart_reason"), str)
            else None,
            low_litter=data.get("low_litter"),
            last_action=data.get("last_action"),
            last_action_end=data.get("last_action_end"),
            last_clean=data.get("last_clean"),
        )
        if isinstance(pets := data.get("pets"), list):
            state.pets = tuple(
                pet for pet in map(Pet.from_dict, pets) if pet is not None
            )
        if isinstance(visits := data.get("visits"), dict):
            for key, value in visits.items():
                if str(key).isdigit() and (restored := PetVisits.from_dict(value)):
                    state.visits[int(key)] = restored
        state.unassigned = UnassignedVisits.from_dict(data.get("unassigned"))
        state._assigned = pairs(data.get("assigned"))
        state.water = WaterScale.from_dict(data.get("water"))
        if state.activity is Activity.PAUSED:
            # Paused before the restart: no grace period, show it right away.
            state._paused_since = float("-inf")
        return state


def settings_payload(path: str, value: Any) -> dict[str, Any]:
    """ATTR_SET_SERVICE fields for one setting; a dotted path nests."""
    payload: dict[str, Any] = {}
    target = payload
    *parents, leaf = path.split(".")
    for part in parents:
        target = target.setdefault(part, {})
    target[leaf] = value
    return payload


def _deep_merge(target: dict[str, Any], source: dict[str, Any]) -> None:
    for key, value in source.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _deep_merge(target[key], value)
        else:
            target[key] = value


def _str_or(value: Any, default: str | None) -> str | None:
    return value if isinstance(value, str) and value else default


def _int_or_none(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None
