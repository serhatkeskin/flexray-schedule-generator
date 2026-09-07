"""The same message set on CAN, CAN FD and FlexRay."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .canbus import DEFAULT_BUSES, Bus, bus_load
from .cluster import CYCLE_COUNT
from .metrics import channel_loads
from .schedule import Schedule


@dataclass(frozen=True)
class Comparison:
    bus: str
    load: float  # share of time the medium carries a frame
    efficiency: float  # payload bits over wire bits
    payload_kbit_s: float
    note: str = ""


def compare(schedule: Schedule, buses: Sequence[Bus] = DEFAULT_BUSES) -> list[Comparison]:
    rows = []
    for bus in buses:
        load = bus_load(schedule.messages, bus)
        oversized = sum(1 for m in schedule.messages if m.size_bytes > bus.max_payload)
        note = f"{oversized} PDUs split into several frames" if oversized else ""
        rows.append(
            Comparison(
                bus.name, load.load, load.efficiency, load.payload_bytes_per_s * 8 / 1000, note
            )
        )

    cluster = schedule.cluster
    frame_bits = cluster.frame_bits(schedule.layout.static_payload_bytes)
    for channel in channel_loads(schedule):
        wire = channel.cells_busy / CYCLE_COUNT * frame_bits / (cluster.cycle_us * 1e-6)
        for frame in schedule.dynamic_frames:
            if channel.channel in frame.message.channels:
                wire += cluster.frame_bits(frame.message.size_bytes) / (
                    frame.message.period_us * 1e-6
                )
        payload_bits = channel.payload_bytes_per_s * 8
        rows.append(
            Comparison(
                f"FlexRay {cluster.bit_rate_mbps:g}M ch {channel.channel}",
                channel.load,
                payload_bits / wire if wire else 0.0,
                payload_bits / 1000,
                "null frames in owned slots count as busy"
                if cluster.protocol == "2.1"
                else "every cycle of a used slot counts as busy (upper bound)",
            )
        )
    return rows
