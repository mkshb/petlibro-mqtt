"""Answer the device's time request (NTP) without the cloud.

Pure Python, no Home Assistant imports.

After every connect the device asks for the time on ntp/post and waits for an
answer. Without one it drops the MQTT connection after about 30 s and tries
again (its connection LED blinks red meanwhile). The cloud answers with the
time zone and the next two DST transitions; the device keeps its own clock
(UTC) and needs no time from the answer.

With the cloud relay both the cloud and the integration could answer. The
cloud's answer carries the request's msgId and came after 0.1-0.3 s in the
captures; `TimeAnswers` makes sure each request gets one answer, from
whoever claims it first.
"""

from __future__ import annotations

from collections import OrderedDict
from datetime import UTC, datetime, tzinfo
from enum import StrEnum
import uuid

from .commands import Command
from .messages import Direction, Message, device_topic

CMD_NTP = "NTP"
NTP_CHANNEL = "ntp"

# How far ahead to look for DST transitions.
_SEARCH_DAYS = 2 * 366
_DAY = 24 * 3600


class TimeAnswerer(StrEnum):
    """Who answered a time request."""

    CLOUD = "cloud"
    LOCAL = "local"


class TimeAnswers:
    """One answer per time request (by msgId), to the first that claims it.

    Bounded: only the last `keep` requests are remembered. The device asks
    once per connection, so a handful is plenty.
    """

    def __init__(self, keep: int = 32) -> None:
        """Remember up to `keep` requests."""
        self._keep = keep
        self._answered: OrderedDict[str, TimeAnswerer] = OrderedDict()

    def claim(self, msg_id: str | None, answerer: TimeAnswerer) -> bool:
        """True if `answerer` may answer: nobody else has for this msgId.

        A request without msgId cannot be matched; it is always answered.
        """
        if not msg_id:
            return True
        if msg_id in self._answered:
            return False
        self._answered[msg_id] = answerer
        while len(self._answered) > self._keep:
            self._answered.popitem(last=False)
        return True

    def answered_by(self, msg_id: str) -> TimeAnswerer | None:
        """Who answered the request, None if nobody (or forgotten)."""
        return self._answered.get(msg_id)


def is_time_reply(message: Message) -> bool:
    """True for an answer to the device's time request (cloud to device)."""
    return (
        message.cmd == CMD_NTP
        and message.topic.channel == NTP_CHANNEL
        and message.topic.direction is Direction.CLOUD
    )


def is_time_request(message: Message) -> bool:
    """True for the device's time request."""
    return (
        message.cmd == CMD_NTP
        and message.topic.channel == NTP_CHANNEL
        and message.topic.direction is Direction.DEVICE
    )


def _offset(tz: tzinfo, epoch: int) -> int:
    offset = datetime.fromtimestamp(epoch, tz).utcoffset()
    return int(offset.total_seconds()) if offset is not None else 0


def dst_transitions(
    tz: tzinfo, after: datetime, count: int = 2
) -> list[tuple[datetime, int]]:
    """The next `count` UTC offset changes after `after`: (moment, new offset).

    Scans day by day, then narrows each change down to the second.
    """
    found: list[tuple[datetime, int]] = []
    start = int(after.timestamp())
    current = _offset(tz, start)
    for day in range(1, _SEARCH_DAYS + 1):
        end = start + day * _DAY
        if (offset := _offset(tz, end)) == current:
            continue
        low, high = end - _DAY, end
        while high - low > 1:
            middle = (low + high) // 2
            if _offset(tz, middle) == current:
                low = middle
            else:
                high = middle
        found.append((datetime.fromtimestamp(high, UTC), offset))
        if len(found) == count:
            break
        current = offset
    return found


def _ms(moment: datetime) -> int:
    return int(moment.timestamp() * 1000)


def time_reply(request: Message, tz: tzinfo, now: datetime) -> Command:
    """The cloud's answer to a time request, for the time zone `tz`.

    Without DST the next offsets are the current one, with transition time 0
    (an assumption: no capture from such a zone yet).
    """
    offset = _offset(tz, int(now.timestamp()))
    transitions: list[tuple[datetime | None, int]] = [*dst_transitions(tz, now)]
    while len(transitions) < 2:
        transitions.append((None, offset))
    (next_at, next_offset), (second_at, second_offset) = transitions
    hours = offset / 3600
    payload = {
        "cmd": CMD_NTP,
        "ts": _ms(now),
        "msgId": request.msg_id,
        "code": 0,
        "calibrationTag": False,
        "timezoneOffsetSeconds": offset,
        "nextDSTOffsetSeconds": next_offset,
        "nextDSTTransitionTs": _ms(next_at) if next_at else 0,
        "secondNextDSTOffsetSeconds": second_offset,
        "secondNextDSTTransitionTs": _ms(second_at) if second_at else 0,
        "timezone": int(hours) if hours.is_integer() else hours,
        "linkId": uuid.uuid4().hex,
    }
    return Command(
        topic=device_topic(
            request.topic.model, request.topic.serial, NTP_CHANNEL, Direction.CLOUD
        ),
        msg_id=str(request.msg_id),
        payload=payload,
    )
