"""Static timing requirements and PDU-to-frame packing.

Every static frame in a cluster has the same payload length (gPayloadLengthStatic), so
small PDUs of one sender that share channels and timing are packed into one frame. A PDU
longer than the static payload is split into fragments that travel in dedicated frames of
the same base cycle, so a receiver sees all fragments of one value in one cycle.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .cluster import REPETITIONS, Cluster
from .kmatrix import Message


class ScheduleError(ValueError):
    """The message set cannot be scheduled with the given cluster parameters."""


@dataclass(frozen=True)
class Requirement:
    """Longest allowed time between two transmissions of a static message.

    ``max_interval_us`` combines the period (rate) and, for a free-running producer, the
    deadline: a value written just after a transmission waits one interval and then the
    frame duration. ``repetition`` is the cycle repetition for interval >= gdCycle; a
    message with a shorter interval needs several slots per cycle (``sub_cycle``).
    """

    message: Message
    max_interval_us: float
    repetition: int

    @property
    def sub_cycle(self) -> bool:
        return self.repetition == 0


def requirement(
    message: Message, cluster: Cluster, frame_us: float, train_us: float = 0.0
) -> Requirement:
    """``train_us`` is the time from the first to the last fragment of a fragmented PDU.

    A free-running producer must not write again before the last fragment of the cycle that
    carries its previous value, or the receiver gets a torn value. So the train shortens the
    allowed interval, and it adds to the age at reception.
    """
    interval = message.period_us
    deadline = message.deadline_us
    if message.producer == "async":
        interval -= train_us
    if deadline is not None:
        if message.producer == "async":
            interval = min(interval, deadline - frame_us - train_us)
        elif cluster.sync_lead_us + train_us + frame_us > deadline:
            raise ScheduleError(
                f"{message.name}: deadline {message.deadline_ms} ms is shorter than the sync "
                f"lead ({cluster.sync_lead_us:.0f} us) plus the frame ({frame_us:.1f} us)"
            )
    if interval <= 0:
        raise ScheduleError(
            f"{message.name}: deadline {message.deadline_ms} ms is shorter than one frame"
        )
    if interval < cluster.cycle_us:
        return Requirement(message, interval, 0)
    fitting = [r for r in REPETITIONS if r * cluster.cycle_us <= interval * (1 + 1e-12)]
    return Requirement(message, interval, max(fitting))


@dataclass(frozen=True)
class Pdu:
    message: str
    offset: int
    length: int
    fragment: int = 0
    fragments: int = 1


@dataclass
class StaticFrame:
    """Frame content plus the timing class every PDU in it shares."""

    sender: str
    channels: tuple[str, ...]
    repetition: int  # 0 = several slots per cycle
    max_interval_us: float
    capacity: int
    pdus: list[Pdu] = field(default_factory=list)
    group: str | None = None  # fragmented message: frames of a group share a base cycle

    @property
    def used_bytes(self) -> int:
        return sum(pdu.length for pdu in self.pdus)

    @property
    def free_bytes(self) -> int:
        return self.capacity - self.used_bytes

    @property
    def sub_cycle(self) -> bool:
        return self.repetition == 0

    @property
    def label(self) -> str:
        return "+".join(
            pdu.message
            if pdu.fragments == 1
            else f"{pdu.message}[{pdu.fragment + 1}/{pdu.fragments}]"
            for pdu in self.pdus
        )


def pack(requirements: list[Requirement], payload_bytes: int) -> list[StaticFrame]:
    """First-fit decreasing per (sender, channels, timing class)."""
    if payload_bytes <= 0:
        raise ScheduleError("static payload length must be positive to carry PDUs")
    frames: list[StaticFrame] = []
    classes: dict[tuple[str, tuple[str, ...], int, float], list[Requirement]] = {}
    for item in requirements:
        message = item.message
        if message.size_bytes > payload_bytes:
            if item.sub_cycle:
                raise ScheduleError(
                    f"{message.name}: {message.size_bytes} bytes need fragmenting, which is "
                    f"not supported below one cycle; raise gPayloadLengthStatic to "
                    f"{message.size_bytes + message.size_bytes % 2} bytes"
                )
            count = math.ceil(message.size_bytes / payload_bytes)
            for index in range(count):
                length = min(payload_bytes, message.size_bytes - index * payload_bytes)
                frame = StaticFrame(
                    message.sender,
                    message.channels,
                    item.repetition,
                    item.max_interval_us,
                    payload_bytes,
                    [Pdu(message.name, 0, length, index, count)],
                    message.name,
                )
                frames.append(frame)
            continue
        # Sub-cycle PDUs only share frames when their interval requirement is identical.
        interval_key = item.max_interval_us if item.sub_cycle else 0.0
        key = (message.sender, message.channels, item.repetition, interval_key)
        classes.setdefault(key, []).append(item)

    for (sender, channels, repetition, _), members in classes.items():
        members.sort(key=lambda item: (-item.message.size_bytes, item.message.name))
        opened: list[StaticFrame] = []
        for item in members:
            target = next((f for f in opened if f.free_bytes >= item.message.size_bytes), None)
            if target is None:
                target = StaticFrame(
                    sender, channels, repetition, item.max_interval_us, payload_bytes
                )
                opened.append(target)
            target.pdus.append(Pdu(item.message.name, target.used_bytes, item.message.size_bytes))
            target.max_interval_us = min(target.max_interval_us, item.max_interval_us)
        frames.extend(opened)
    return frames
