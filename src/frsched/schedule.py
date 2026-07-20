"""Generate a complete FlexRay schedule from a cluster and a K-Matrix."""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field

from .allocation import SlotGrid, Triggering, allocate
from .cluster import C_STATIC_SLOT_ID_MAX, Cluster, ConfigError, CycleLayout, build_layout
from .dynamic import DynamicFrame, DynamicTiming, analyse, assign_frame_ids, latest_tx_per_node
from .kmatrix import Message, check_against_cluster
from .packing import Requirement, ScheduleError, StaticFrame, pack, requirement


@dataclass(frozen=True)
class StaticTiming:
    """Timing of one static message as scheduled."""

    message: str
    slots: tuple[int, ...]
    base_cycle: int
    repetition: int  # 1 also for several slots per cycle
    interval_us: float  # longest time between two transmissions
    train_us: float  # first to last fragment of a fragmented PDU, else 0
    response_us: float  # longest age at complete reception
    period_us: float
    deadline_us: float | None
    producer: str = "async"

    @property
    def meets_rate(self) -> bool:
        """Every value gets through: for a free-running producer the next write must come
        after the last fragment of the cycle that carries the current one."""
        train = self.train_us if self.producer == "async" else 0.0
        return self.interval_us + train <= self.period_us * (1 + 1e-12)

    @property
    def meets_deadline(self) -> bool:
        return self.deadline_us is None or self.response_us <= self.deadline_us * (1 + 1e-12)

    @property
    def oversampling(self) -> float:
        return self.period_us / self.interval_us


@dataclass(frozen=True)
class SweepPoint:
    """One candidate gPayloadLengthStatic and what it costs."""

    payload_bytes: int
    static_slot_mt: int
    frames: int = 0
    slots_owned: int = 0
    highest_slot: int = 0
    static_slots: int = 0
    minislots: int = 0
    feasible: bool = False
    reason: str = ""

    @property
    def static_segment_mt(self) -> int:
        return self.static_slots * self.static_slot_mt

    @property
    def owned_mt(self) -> int:
        """Static time per cycle taken by owned slots: data, null or sync frames every cycle."""
        return self.slots_owned * self.static_slot_mt


@dataclass
class Schedule:
    cluster: Cluster
    messages: list[Message]
    layout: CycleLayout
    frames: list[StaticFrame]
    triggerings: list[Triggering]
    key_slots: dict[str, int]
    slots_used: int  # highest static slot ID in use
    slots_owned: int  # static slots with an owner on any channel
    static_timing: dict[str, StaticTiming]
    dynamic_frames: list[DynamicFrame]
    dynamic_timing: list[DynamicTiming]
    latest_tx: dict[str, int]
    sweep: list[SweepPoint] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def static_messages(self) -> list[Message]:
        return [m for m in self.messages if m.segment == "static"]

    @property
    def dynamic_messages(self) -> list[Message]:
        return [m for m in self.messages if m.segment == "dynamic"]

    def message(self, name: str) -> Message:
        return next(m for m in self.messages if m.name == name)

    def frame_triggerings(self, frame: int) -> list[Triggering]:
        return [t for t in self.triggerings if t.frame == frame]

    @property
    def deadline_misses(self) -> list[str]:
        misses = [
            t.message
            for t in self.static_timing.values()
            if not (t.meets_deadline and t.meets_rate)
        ]
        misses += sorted({t.message for t in self.dynamic_timing if not t.meets_deadline})
        return misses


@dataclass
class _Plan:
    layout: CycleLayout
    frames: list[StaticFrame]
    triggerings: list[Triggering]
    key_slots: dict[str, int]
    grid: SlotGrid


def _slot_limit(cluster: Cluster, slot_mt: int) -> int:
    room = cluster.macro_per_cycle - cluster.nit_mt - cluster.symbol_window_mt
    return min(C_STATIC_SLOT_ID_MAX, room // slot_mt)


def _plan(cluster: Cluster, static: list[Message], dynamic: list[Message], payload: int) -> _Plan:
    slot_mt = cluster.static_slot_mt(payload)
    frame_us = cluster.frame_us(payload)
    limit = cluster.static_slots or _slot_limit(cluster, slot_mt)
    if limit < 2:
        raise ScheduleError(f"a {slot_mt} MT static slot leaves room for fewer than two slots")
    slot_us = slot_mt * cluster.macrotick_us
    requirements: list[Requirement] = [
        # Fragments of one PDU are placed in consecutive slots where possible.
        requirement(m, cluster, frame_us, (math.ceil(m.size_bytes / payload) - 1) * slot_us)
        for m in static
    ]
    frames = pack(requirements, payload) if requirements else []
    triggerings, key_slots, grid = allocate(
        frames,
        protocol=cluster.protocol,
        channels=cluster.channels,
        slots=limit,
        sync_nodes=tuple(node.name for node in cluster.sync_nodes),
        cycle_us=cluster.cycle_us,
        slot_us=slot_us,
    )
    if cluster.static_slots is None:
        # Spare slots for later ECUs or PDUs are counted on the slots actually owned; free
        # slots between owned ones (spacing for sub-cycle PDUs) already count as spare.
        spare = math.ceil(grid.owned * (1 + cluster.spare_static_slots_percent / 100))
        slots = min(max(2, grid.highest_used, spare), limit)
    else:
        slots = cluster.static_slots
    layout = build_layout(cluster, payload, slots)
    if dynamic:
        if layout.minislots == 0:
            raise ScheduleError("dynamic messages need minislots but the dynamic segment is empty")
        probe = assign_frame_ids(dynamic, cluster, layout)
        latest = latest_tx_per_node(probe, cluster, layout.minislots)
        for frame in probe:
            position = 1 + frame.frame_id - layout.first_dynamic_slot
            if position > latest[frame.sender]:
                raise ScheduleError(
                    f"{frame.message.name}: dynamic frame ID {frame.frame_id} starts at minislot "
                    f"{position}, after pLatestTx {latest[frame.sender]} of {frame.sender}"
                )
    return _Plan(layout, frames, triggerings, key_slots, grid)


def _static_timing(
    cluster: Cluster, plan: _Plan, messages: list[Message]
) -> dict[str, StaticTiming]:
    layout = plan.layout
    frame_us = cluster.frame_us(layout.static_payload_bytes)
    by_message: dict[str, list[Triggering]] = {}
    for trig in plan.triggerings:
        for pdu in plan.frames[trig.frame].pdus:
            by_message.setdefault(pdu.message, []).append(trig)
    result = {}
    for message in messages:
        trigs = sorted(by_message[message.name], key=lambda t: t.slot)
        slots = tuple(t.slot for t in trigs)
        first = trigs[0]
        if plan.frames[first.frame].sub_cycle:
            points = [layout.static_action_point_us(s) for s in slots]
            gaps = [b - a for a, b in itertools.pairwise(points)]
            gaps.append(cluster.cycle_us - (points[-1] - points[0]))
            interval = max(gaps)
            train = 0.0
        else:
            interval = first.repetition * cluster.cycle_us
            # Fragments: a value is complete after the last fragment of the same cycle.
            train = (slots[-1] - slots[0]) * layout.static_slot_us
        if message.producer == "sync":
            response = cluster.sync_lead_us + train + frame_us
        else:
            response = interval + train + frame_us
        result[message.name] = StaticTiming(
            message.name,
            slots,
            first.base_cycle,
            first.repetition,
            interval,
            train,
            response,
            message.period_us,
            message.deadline_us,
            message.producer,
        )
    return result


def generate(cluster: Cluster, messages: list[Message]) -> Schedule:
    """Choose gPayloadLengthStatic and gNumberOfStaticSlots (unless fixed) and schedule."""
    warnings = cluster.validate()
    check_against_cluster(messages, cluster)
    static = [m for m in messages if m.segment == "static"]
    dynamic = [m for m in messages if m.segment == "dynamic"]

    if cluster.static_payload_bytes is not None:
        candidates = [cluster.static_payload_bytes]
    else:
        largest = max((m.size_bytes for m in static), default=2)
        candidates = list(range(2, min(254, largest + largest % 2) + 1, 2))

    sweep: list[SweepPoint] = []
    best: tuple[tuple[int, int, int], _Plan] | None = None
    for payload in candidates:
        slot_mt = cluster.static_slot_mt(payload)
        try:
            plan = _plan(cluster, static, dynamic, payload)
        except (ScheduleError, ConfigError) as error:
            sweep.append(SweepPoint(payload, slot_mt, reason=str(error)))
            continue
        point = SweepPoint(
            payload,
            slot_mt,
            len(plan.frames),
            plan.grid.owned,
            plan.grid.highest_used,
            plan.layout.static_slots,
            plan.layout.minislots,
            True,
        )
        sweep.append(point)
        # Shortest static segment leaves the most room for the dynamic segment; among equal
        # segments, fewer owned slots mean fewer null frames and more slots to grow into.
        score = (point.static_segment_mt, point.owned_mt, payload)
        if best is None or score < best[0]:
            best = (score, plan)
    if best is None:
        reasons = sorted({point.reason for point in sweep})
        raise ScheduleError("no feasible schedule: " + "; ".join(reasons[:3]))
    plan = best[1]
    layout = plan.layout

    dynamic_frames = assign_frame_ids(dynamic, cluster, layout) if dynamic else []
    dynamic_timing = analyse(dynamic_frames, cluster, layout) if dynamic else []
    schedule = Schedule(
        cluster=cluster,
        messages=messages,
        layout=layout,
        frames=plan.frames,
        triggerings=plan.triggerings,
        key_slots=plan.key_slots,
        slots_used=plan.grid.highest_used,
        slots_owned=plan.grid.owned,
        static_timing=_static_timing(cluster, plan, static),
        dynamic_frames=dynamic_frames,
        dynamic_timing=dynamic_timing,
        latest_tx=latest_tx_per_node(dynamic_frames, cluster, layout.minislots),
        sweep=sweep,
        warnings=warnings,
    )
    schedule.warnings.extend(_schedule_warnings(schedule))
    return schedule


def _schedule_warnings(schedule: Schedule) -> list[str]:
    cluster = schedule.cluster
    notes = []
    frame_us = cluster.frame_us(schedule.layout.static_payload_bytes)
    for timing in schedule.static_timing.values():
        message = schedule.message(timing.message)
        deadline_bound = (
            message.producer == "async"
            and message.deadline_us is not None
            and message.deadline_us - frame_us < message.period_us
        )
        if timing.oversampling >= 1.5 and len(timing.slots) == 1 and not deadline_bound:
            notes.append(
                f"{timing.message}: period {timing.period_us / 1000:g} ms is served every "
                f"{timing.interval_us / 1000:g} ms (repetition {timing.repetition}), "
                f"{timing.oversampling:.1f}x the requested rate"
            )
    buffers: dict[str, int] = {}
    for trig in schedule.triggerings:
        buffers[trig.sender] = buffers.get(trig.sender, 0) + len(trig.channels)
    for frame in schedule.dynamic_frames:
        buffers[frame.sender] = buffers.get(frame.sender, 0) + len(frame.message.channels)
    for node, count in sorted(buffers.items()):
        if count > cluster.message_buffers_per_node:
            notes.append(
                f"{node} needs {count} transmit buffers, more than the "
                f"{cluster.message_buffers_per_node} its controller provides"
            )
    for dyn in schedule.dynamic_timing:
        if dyn.response_us > schedule.message(dyn.message).period_us:
            notes.append(
                f"{dyn.message} on {dyn.channel}: response bound exceeds the minimum "
                "inter-arrival time, so a non-queued buffer may lose updates"
            )
    return notes
