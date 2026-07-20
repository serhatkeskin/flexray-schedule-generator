"""Slot occupancy and bandwidth figures of a generated schedule.

Busy time counts what is on the wire. A node that owns a static slot sends a null frame in
every cycle where it has no frame to send (v2.1 section 9.3.2.1.1), so under v2.1 an owned
slot is busy in all 64 cycles. Under v3.0 slot multiplexing, cycles nobody is configured for
are assumed silent, except the key slots, which carry a sync frame every cycle.
"""

from __future__ import annotations

from dataclasses import dataclass

from .cluster import CYCLE_COUNT
from .schedule import Schedule


@dataclass(frozen=True)
class ChannelLoad:
    channel: str
    static_slots: int
    slots_in_use: int
    cells_assigned: int  # (slot, cycle) pairs with a configured frame
    cells_busy: int  # (slot, cycle) pairs with any frame on the wire, null frames included
    payload_bytes_per_s: float  # PDU bytes, static and worst-case dynamic
    static_busy_us: float  # average per cycle
    dynamic_busy_us: float  # average per cycle at maximum event rates
    dynamic_minislots_worst: int  # all dynamic frames in one cycle
    cycle_us: float

    @property
    def cells_total(self) -> int:
        return self.static_slots * CYCLE_COUNT

    @property
    def static_cell_utilisation(self) -> float:
        return self.cells_assigned / self.cells_total if self.cells_total else 0.0

    @property
    def load(self) -> float:
        """Average share of the cycle the medium carries a frame."""
        return (self.static_busy_us + self.dynamic_busy_us) / self.cycle_us


@dataclass(frozen=True)
class NodeUsage:
    node: str
    static_slots: dict[str, int]
    triggerings: int
    tx_buffers: int
    payload_bytes_per_s: float


def channel_loads(schedule: Schedule) -> list[ChannelLoad]:
    cluster, layout = schedule.cluster, schedule.layout
    frame_us = cluster.frame_us(layout.static_payload_bytes)
    loads = []
    for channel in cluster.channels:
        owned: set[int] = set(schedule.key_slots.values())
        assigned = 0
        busy_masks: dict[int, int] = dict.fromkeys(owned, (1 << CYCLE_COUNT) - 1)
        payload = 0.0
        for trig in schedule.triggerings:
            if channel not in trig.channels:
                continue
            owned.add(trig.slot)
            assigned += len(trig.cycles())
            busy_masks[trig.slot] = busy_masks.get(trig.slot, 0) | trig.mask
            used = schedule.frames[trig.frame].used_bytes
            payload += used * len(trig.cycles()) / (CYCLE_COUNT * cluster.cycle_us * 1e-6)
        if cluster.protocol == "2.1":
            busy = len(owned) * CYCLE_COUNT
        else:
            busy = sum(bin(mask).count("1") for mask in busy_masks.values())
        dynamic_busy = 0.0
        minislots = 0
        for frame in schedule.dynamic_frames:
            if channel not in frame.message.channels:
                continue
            dynamic_busy += frame.frame_us * cluster.cycle_us / frame.message.period_us
            minislots += frame.minislots
            payload += frame.message.size_bytes / (frame.message.period_us * 1e-6)
        loads.append(
            ChannelLoad(
                channel=channel,
                static_slots=layout.static_slots,
                slots_in_use=len(owned),
                cells_assigned=assigned,
                cells_busy=busy,
                payload_bytes_per_s=payload,
                static_busy_us=busy / CYCLE_COUNT * frame_us,
                dynamic_busy_us=dynamic_busy,
                dynamic_minislots_worst=minislots,
                cycle_us=cluster.cycle_us,
            )
        )
    return loads


def node_usage(schedule: Schedule) -> list[NodeUsage]:
    cluster = schedule.cluster
    usage = []
    for node in cluster.nodes:
        slots = {
            ch: len(
                {t.slot for t in schedule.triggerings if t.sender == node.name and ch in t.channels}
                | ({schedule.key_slots[node.name]} if node.name in schedule.key_slots else set())
            )
            for ch in cluster.channels
        }
        trigs = [t for t in schedule.triggerings if t.sender == node.name]
        dyn = [f for f in schedule.dynamic_frames if f.sender == node.name]
        payload = sum(
            schedule.frames[t.frame].used_bytes
            * len(t.channels)
            * len(t.cycles())
            / (CYCLE_COUNT * cluster.cycle_us * 1e-6)
            for t in trigs
        ) + sum(
            f.message.size_bytes * len(f.message.channels) / (f.message.period_us * 1e-6)
            for f in dyn
        )
        usage.append(
            NodeUsage(
                node=node.name,
                static_slots=slots,
                triggerings=len(trigs) + len(dyn),
                tx_buffers=sum(len(t.channels) for t in trigs)
                + sum(len(f.message.channels) for f in dyn),
                payload_bytes_per_s=payload,
            )
        )
    return usage
