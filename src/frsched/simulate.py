"""Cycle-level replay of a schedule, used to check the analytical bounds.

The simulator does not use the analysis: it places every frame on the time axis from the
cycle layout, lets producers write values (static) or release events (dynamic) and
measures the age of each value at complete reception.

Static PDUs use non-queued transmit buffers: the controller samples the buffer at the
action point of each owned slot and a new write replaces an unsent value (a lost update).
A fragmented PDU is delivered only by a cycle in which no write fell between its first and
last fragment; otherwise that cycle carries a torn value.

Dynamic frames queue their releases (FIFO). In every cycle the minislot counter walks
through the dynamic slots; a pending frame starts at its slot's minislot action point if
the counter has not passed the sender's pLatestTx, otherwise it is displaced.
"""

from __future__ import annotations

import bisect
import itertools
import math
import random
from collections import deque
from dataclasses import dataclass
from typing import Literal

from .cluster import CYCLE_COUNT
from .schedule import Schedule

Mode = Literal["random", "adversarial"]


@dataclass(frozen=True)
class Observation:
    message: str
    channel: str
    segment: str
    delivered: int
    max_latency_us: float
    bound_us: float
    lost_updates: int = 0
    torn_cycles: int = 0
    displacements: int = 0

    @property
    def within_bound(self) -> bool:
        return self.max_latency_us <= self.bound_us + 1e-6


@dataclass(frozen=True)
class Transmission:
    channel: str
    start_us: float
    end_us: float
    slot: int
    sender: str


@dataclass(frozen=True)
class _Samples:
    first: list[float]  # first fragment sampled
    last: list[float]  # last fragment sampled
    complete: list[float]  # last fragment received


def _static_samples(schedule: Schedule, name: str, cycles: int) -> _Samples:
    layout, cluster = schedule.layout, schedule.cluster
    frame_us = cluster.frame_us(layout.static_payload_bytes)
    trigs = [
        t
        for t in schedule.triggerings
        if any(p.message == name for p in schedule.frames[t.frame].pdus)
    ]
    sub_cycle = schedule.frames[trigs[0].frame].sub_cycle
    first: list[float] = []
    last: list[float] = []
    for n in range(cycles):
        active = [t for t in trigs if (n % CYCLE_COUNT) % t.repetition == t.base_cycle]
        if not active:
            continue
        points = sorted(
            n * cluster.cycle_us + layout.static_action_point_us(t.slot) for t in active
        )
        if sub_cycle:
            first += points
            last += points
        else:
            first.append(points[0])
            last.append(points[-1])
    return _Samples(first, last, [t + frame_us for t in last])


def simulate_static(
    schedule: Schedule, *, cycles: int = 4 * CYCLE_COUNT, mode: Mode = "random", seed: int = 0
) -> list[Observation]:
    """Replay every static PDU; ``adversarial`` writes just after a sample, ``random`` anywhere."""
    rng = random.Random(seed)
    cluster = schedule.cluster
    observations = []
    for message in schedule.static_messages:
        # Slow PDUs (a 1 s odometer on a 5 ms cycle) need a longer replay to see several writes.
        timing = schedule.static_timing[message.name]
        span = max(message.period_us, timing.interval_us) * 4
        horizon = max(cycles, math.ceil(span / cluster.cycle_us) + CYCLE_COUNT)
        samples = _static_samples(schedule, message.name, horizon)
        if message.producer == "sync":
            writes = [t - cluster.sync_lead_us for t in samples.first]
        else:
            if mode == "adversarial":
                phase = samples.first[0] + 1e-3
            else:
                phase = samples.first[0] + rng.uniform(0, message.period_us)
            count = int((samples.first[-1] - phase) // message.period_us) + 1
            writes = [phase + i * message.period_us for i in range(max(0, count))]
        latencies: list[float] = []
        lost = torn = 0
        for i, write in enumerate(writes):
            following = writes[i + 1] if i + 1 < len(writes) else float("inf")
            j = bisect.bisect_right(samples.first, write)
            if j == len(samples.first):
                break
            # A sample at time t takes the latest write strictly before t.
            if following < samples.first[j]:
                lost += 1
            elif following < samples.last[j]:
                torn += 1
                lost += 1
            else:
                latencies.append(samples.complete[j] - write)
        observations.append(
            Observation(
                message.name,
                message.channels[0],
                "static",
                len(latencies),
                max(latencies, default=0.0),
                schedule.static_timing[message.name].response_us,
                lost,
                torn,
            )
        )
    return observations


def simulate_dynamic(
    schedule: Schedule, *, cycles: int = 4 * CYCLE_COUNT, mode: Mode = "random", seed: int = 0
) -> list[Observation]:
    """Replay event-triggered frames; ``adversarial`` releases everything at its maximum rate
    from time zero, ``random`` adds random phases and exponential gaps above the minimum."""
    rng = random.Random(seed)
    cluster, layout = schedule.cluster, schedule.layout
    horizon = (cycles - 3) * cluster.cycle_us
    releases: dict[str, list[float]] = {}
    for dynamic_frame in schedule.dynamic_frames:
        period = dynamic_frame.message.period_us
        t = 0.0 if mode == "adversarial" else rng.uniform(0, period)
        times = []
        while t < horizon:
            times.append(t)
            t += period if mode == "adversarial" else period + rng.expovariate(2 / period)
        releases[dynamic_frame.message.name] = times

    observations = []
    for channel in cluster.channels:
        frames = sorted(
            (f for f in schedule.dynamic_frames if channel in f.message.channels),
            key=lambda f: f.frame_id,
        )
        if not frames:
            continue
        by_id = {f.frame_id: f for f in frames}
        source = {f.message.name: deque(releases[f.message.name]) for f in frames}
        waiting: dict[str, deque[float]] = {f.message.name: deque() for f in frames}
        latencies: dict[str, list[float]] = {f.message.name: [] for f in frames}
        displaced = dict.fromkeys(latencies, 0)
        for n in range(cycles):
            counter = 1
            for frame_id in range(layout.first_dynamic_slot, frames[-1].frame_id + 1):
                frame = by_id.get(frame_id)
                if frame is None:
                    counter += 1
                    continue
                name = frame.message.name
                reachable = counter <= layout.minislots
                decision = n * cluster.cycle_us + layout.minislot_action_point_us(
                    min(counter, layout.minislots)
                )
                while source[name] and source[name][0] < decision:
                    waiting[name].append(source[name].popleft())
                if not waiting[name]:
                    counter += 1
                elif reachable and counter <= schedule.latest_tx[frame.sender]:
                    latencies[name].append(decision + frame.frame_us - waiting[name].popleft())
                    counter += frame.minislots
                else:
                    displaced[name] += 1
                    counter += 1
        bounds = {t.message: t.response_us for t in schedule.dynamic_timing if t.channel == channel}
        for frame in frames:
            name = frame.message.name
            observations.append(
                Observation(
                    name,
                    channel,
                    "dynamic",
                    len(latencies[name]),
                    max(latencies[name], default=0.0),
                    bounds[name],
                    displacements=displaced[name],
                )
            )
    return observations


def transmissions(schedule: Schedule, cycles: int = CYCLE_COUNT) -> list[Transmission]:
    """Every frame on the wire over ``cycles`` cycles: static data, null and sync frames, plus
    all dynamic frames sent in every cycle (the densest dynamic segment the IDs allow).

    Raises AssertionError if two senders are configured for one slot, channel and cycle.
    """
    cluster, layout = schedule.cluster, schedule.layout
    frame_us = cluster.frame_us(layout.static_payload_bytes)
    owner: dict[tuple[str, int], str] = {}
    for node, slot in schedule.key_slots.items():
        for ch in cluster.channels:
            owner[(ch, slot)] = node
    if cluster.protocol == "2.1":
        for trig in schedule.triggerings:
            for ch in trig.channels:
                owner.setdefault((ch, trig.slot), trig.sender)
    out = []
    for n in range(cycles):
        cycle_start = n * cluster.cycle_us
        senders = dict(owner)
        configured: dict[tuple[str, int], str] = {}
        for trig in schedule.triggerings:
            if (n % CYCLE_COUNT) % trig.repetition != trig.base_cycle:
                continue
            for ch in trig.channels:
                key = (ch, trig.slot)
                if key in configured:
                    raise AssertionError(
                        f"cycle {n}: slot {trig.slot} on {ch} configured for "
                        f"{configured[key]} and {trig.sender}"
                    )
                if key in owner and owner[key] != trig.sender:
                    raise AssertionError(
                        f"cycle {n}: slot {trig.slot} on {ch} owned by {owner[key]}, "
                        f"configured for {trig.sender}"
                    )
                configured[key] = senders[key] = trig.sender
        for (ch, slot), sender in sorted(senders.items()):
            start = cycle_start + layout.static_action_point_us(slot)
            out.append(Transmission(ch, start, start + frame_us, slot, sender))
        by_id = {f.frame_id: f for f in schedule.dynamic_frames}
        for ch in cluster.channels:
            counter = 1
            for frame_id in range(layout.first_dynamic_slot, max(by_id, default=0) + 1):
                frame = by_id.get(frame_id)
                if (
                    frame is None
                    or ch not in frame.message.channels
                    or counter > schedule.latest_tx[frame.sender]
                ):
                    counter += 1
                    continue
                start = cycle_start + layout.minislot_action_point_us(counter)
                out.append(
                    Transmission(ch, start, start + frame.frame_us, frame.frame_id, frame.sender)
                )
                counter += frame.minislots
    return out


def check_wire(schedule: Schedule, cycles: int = CYCLE_COUNT) -> int:
    """Check frames never overlap and stay inside their slot or segment; return frame count."""
    layout, cluster = schedule.layout, schedule.cluster
    frames = transmissions(schedule, cycles)
    for ch in cluster.channels:
        on_channel = sorted((t for t in frames if t.channel == ch), key=lambda t: t.start_us)
        for a, b in itertools.pairwise(on_channel):
            if b.start_us < a.end_us:
                raise AssertionError(
                    f"{ch}: frame in slot {b.slot} starts before slot {a.slot} ends"
                )
    for t in frames:
        offset = t.start_us % cluster.cycle_us
        end = t.end_us - (t.start_us - offset)
        if t.slot <= layout.static_slots:
            slot_end = t.slot * layout.static_slot_us
        else:
            slot_end = layout.symbol_window_start_us
        if end > slot_end + 1e-9:
            raise AssertionError(
                f"{t.channel}: frame in slot {t.slot} overruns its slot or segment"
            )
    return len(frames)
