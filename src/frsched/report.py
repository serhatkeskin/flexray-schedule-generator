"""Markdown report of a schedule, its timing analysis and its validation."""

from __future__ import annotations

import math
from collections.abc import Sequence

from .compare import Comparison
from .export import cluster_parameters
from .metrics import channel_loads, node_usage
from .schedule import Schedule
from .simulate import Observation


def _table(header: Sequence[str], rows: Sequence[Sequence[object]]) -> list[str]:
    align = [
        "---:" if rows and isinstance(rows[0][i], int | float) else "---"
        for i in range(len(header))
    ]
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join(align) + "|"]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return [*lines, ""]


def _ms(us: float | None) -> str:
    if us is None:
        return "-"
    if math.isinf(us):
        return "unbounded"
    return f"{us / 1000:.2f}"


def render(
    schedule: Schedule,
    comparison: Sequence[Comparison],
    observations: Sequence[Observation],
    images: dict[str, str] | None = None,
) -> str:
    cluster, layout = schedule.cluster, schedule.layout
    images = images or {}
    static_ms = layout.static_segment_mt * cluster.macrotick_us / 1000
    dynamic_ms = layout.dynamic_segment_mt * cluster.macrotick_us / 1000
    misses = schedule.deadline_misses
    out = [
        f"# FlexRay schedule: {cluster.name}",
        "",
        f"{len(schedule.static_messages)} static and {len(schedule.dynamic_messages)} dynamic "
        f"PDUs from {len(cluster.nodes)} nodes on a {cluster.bit_rate_mbps:g} Mbit/s, "
        f"{cluster.cycle_us / 1000:g} ms cycle (protocol {cluster.protocol}). "
        f"Static segment {static_ms:.2f} ms ({layout.static_slots} slots, "
        f"{schedule.slots_owned} owned), dynamic segment {dynamic_ms:.2f} ms "
        f"({layout.minislots} minislots). "
        + (
            "All rate and deadline requirements hold."
            if not misses
            else f"Requirements missed: {', '.join(misses)}."
        ),
        "",
        "## Cluster parameters",
        "",
    ]
    params = cluster_parameters(schedule)
    out += _table(["parameter", "value"], [[k, v] for k, v in params.items()])
    out.append(
        f"Key slots (sync frames): {', '.join(f'{n} {s}' for n, s in schedule.key_slots.items())}."
    )
    out.append("")

    out += ["## Slot and bandwidth use", ""]
    if "matrix" in images:
        out += [f"![Static segment matrix]({images['matrix']})", ""]
    out += _table(
        [
            "channel",
            "slots owned",
            "cells assigned",
            "busy incl. null frames",
            "load",
            "payload kbit/s",
            "dynamic minislots, all frames at once",
        ],
        [
            [
                f"{c.channel}",
                f"{c.slots_in_use} / {c.static_slots}",
                f"{c.cells_assigned} / {c.cells_total} ({c.static_cell_utilisation:.0%})",
                c.cells_busy,
                f"{c.load:.1%}",
                f"{c.payload_bytes_per_s * 8 / 1000:.1f}",
                f"{c.dynamic_minislots_worst} / {layout.minislots}",
            ]
            for c in channel_loads(schedule)
        ],
    )
    out += _table(
        [
            "node",
            *[f"slots {ch}" for ch in cluster.channels],
            "triggerings",
            "TX buffers",
            "payload kbit/s",
        ],
        [
            [
                u.node,
                *[u.static_slots[ch] for ch in cluster.channels],
                u.triggerings,
                u.tx_buffers,
                f"{u.payload_bytes_per_s * 8 / 1000:.1f}",
            ]
            for u in node_usage(schedule)
        ],
    )

    out += [
        "## Static PDUs",
        "",
        "Interval: longest time between two transmissions. Response: longest age of a value "
        "at complete reception (free-running producer: one interval plus fragment train plus "
        "frame; synchronised producer: lead time plus train plus frame).",
        "",
    ]
    rows = []
    for t in schedule.static_timing.values():
        ok = "yes" if t.meets_rate and t.meets_deadline else "**no**"
        rows.append(
            [
                t.message,
                ", ".join(map(str, t.slots)),
                f"{t.base_cycle}/{t.repetition}",
                _ms(t.period_us),
                _ms(t.interval_us),
                _ms(t.response_us),
                _ms(t.deadline_us),
                ok,
            ]
        )
    out += _table(
        [
            "PDU",
            "slot(s)",
            "base/rep",
            "period ms",
            "interval ms",
            "response ms",
            "deadline ms",
            "ok",
        ],
        rows,
    )

    out += [
        "## Dynamic segment",
        "",
        "Frame IDs follow deadline-monotonic priority. pLatestTx is the Constraint 36 limit "
        "for the longest frame of each sender. Displaced: cycles a frame can lose to "
        "lower IDs before it is sent.",
        "",
    ]
    out += _table(
        [
            "ID",
            "PDU",
            "ch",
            "minislots",
            "start minislot (best..worst)",
            "pLatestTx",
            "displaced",
            "response ms",
            "deadline ms",
            "ok",
        ],
        [
            [
                t.frame_id,
                t.message,
                t.channel,
                next(f.minislots for f in schedule.dynamic_frames if f.frame_id == t.frame_id),
                f"{t.earliest_minislot}..{t.latest_minislot}",
                t.latest_tx,
                "unbounded" if math.isinf(t.displaced_cycles) else int(t.displaced_cycles),
                _ms(t.response_us),
                _ms(t.deadline_us),
                "yes" if t.meets_deadline else "**no**",
            ]
            for t in schedule.dynamic_timing
        ],
    )
    if "headroom" in images:
        out += [f"![Dynamic headroom]({images['headroom']})", ""]

    out += ["## Bus comparison", ""]
    if "comparison" in images:
        out += [f"![Load comparison]({images['comparison']})", ""]
    out += _table(
        ["bus", "worst-case load", "payload / wire bits", "payload kbit/s", "note"],
        [
            [c.bus, f"{c.load:.1%}", f"{c.efficiency:.0%}", f"{c.payload_kbit_s:.1f}", c.note]
            for c in comparison
        ],
    )

    out += ["## Validation by simulation", ""]
    if observations:
        worst = max(observations, key=lambda o: o.max_latency_us / o.bound_us if o.bound_us else 0)
        violations = [o for o in observations if not o.within_bound]
        out += [
            f"{len(observations)} PDU/channel pairs replayed cycle by cycle; "
            f"{len(violations)} exceeded their bound, {sum(o.lost_updates for o in observations)} "
            f"lost updates, {sum(o.torn_cycles for o in observations)} torn fragment trains. "
            f"Closest to its bound: {worst.message} on {worst.channel} at "
            f"{worst.max_latency_us / worst.bound_us:.1%}.",
            "",
        ]
    if "validation" in images:
        out += [f"![Bound vs simulation]({images['validation']})", ""]

    out += ["## Static payload length", ""]
    if "sweep" in images:
        out += [f"![Payload sweep]({images['sweep']})", ""]
    feasible = sorted(
        (p for p in schedule.sweep if p.feasible),
        key=lambda p: (p.static_segment_mt, p.owned_mt, p.payload_bytes),
    )[:5]
    out += ["Best five candidates (shortest static segment, then least owned-slot time):", ""]
    out += _table(
        [
            "payload B",
            "gdStaticSlot MT",
            "frames",
            "slots owned",
            "static slots",
            "static segment us",
            "owned-slot time us",
        ],
        [
            [
                p.payload_bytes,
                p.static_slot_mt,
                p.frames,
                p.slots_owned,
                p.static_slots,
                p.static_segment_mt * cluster.macrotick_us,
                p.owned_mt * cluster.macrotick_us,
            ]
            for p in feasible
        ],
    )
    if schedule.warnings:
        out += ["## Warnings", "", *[f"- {w}" for w in schedule.warnings], ""]
    return "\n".join(out)
