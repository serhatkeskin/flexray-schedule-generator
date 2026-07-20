"""What-if studies on a generated schedule."""

from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass

from .cluster import ConfigError, build_layout
from .dynamic import analyse, assign_frame_ids, latest_tx_per_node
from .schedule import Schedule
from .simulate import simulate_dynamic


@dataclass(frozen=True)
class HeadroomPoint:
    static_slots: int
    minislots: int
    bounds_ms: dict[str, float]  # worst channel
    simulated_ms: dict[str, float]  # worst channel, worst run
    deadlines_ms: dict[str, float]

    @property
    def all_deadlines_met(self) -> bool:
        return all(self.bounds_ms[name] <= self.deadlines_ms[name] for name in self.bounds_ms)


def with_static_slots(schedule: Schedule, static_slots: int) -> Schedule:
    """The same static schedule with more spare static slots and a shorter dynamic segment."""
    if static_slots < schedule.slots_used:
        raise ValueError(f"{static_slots} static slots cannot hold slot {schedule.slots_used}")
    cluster = schedule.cluster
    layout = build_layout(cluster, schedule.layout.static_payload_bytes, static_slots)
    frames = assign_frame_ids(schedule.dynamic_messages, cluster, layout)
    return dataclasses.replace(
        schedule,
        layout=layout,
        dynamic_frames=frames,
        dynamic_timing=analyse(frames, cluster, layout),
        latest_tx=latest_tx_per_node(frames, cluster, layout.minislots),
        warnings=[],
    )


def dynamic_headroom(
    schedule: Schedule, *, step: int = 1, seeds: int = 3, cycles: int = 256
) -> list[HeadroomPoint]:
    """Grow the static segment slot by slot until some dynamic frame can no longer be bounded."""
    points = []
    static_slots = schedule.slots_used
    while True:
        try:
            variant = with_static_slots(schedule, static_slots)
        except ConfigError:
            break
        bounds: dict[str, float] = {}
        for timing in variant.dynamic_timing:
            bounds[timing.message] = max(bounds.get(timing.message, 0.0), timing.response_us / 1000)
        if any(math.isinf(value) for value in bounds.values()):
            break
        seen: dict[str, float] = {}
        for seed in range(seeds):
            for mode in ("adversarial", "random"):
                for obs in simulate_dynamic(variant, cycles=cycles, mode=mode, seed=seed):
                    seen[obs.message] = max(seen.get(obs.message, 0.0), obs.max_latency_us / 1000)
        deadlines = {m.name: (m.deadline_ms or m.period_ms) for m in variant.dynamic_messages}
        points.append(
            HeadroomPoint(static_slots, variant.layout.minislots, bounds, seen, deadlines)
        )
        static_slots += step
    return points
