"""Write a schedule as JSON, CSV and a C configuration header."""

from __future__ import annotations

import csv
import io
import json
import math
import re
from typing import Any

from . import __version__
from .cluster import CYCLE_COUNT
from .schedule import Schedule


def _channels(channels: tuple[str, ...]) -> str:
    return "".join(channels)


def cluster_parameters(schedule: Schedule) -> dict[str, Any]:
    """Global parameters in FlexRay naming, as a configuration tool would hand them over."""
    cluster, layout = schedule.cluster, schedule.layout
    return {
        "protocol": cluster.protocol,
        "gChannels": _channels(cluster.channels),
        "bit_rate_mbps": cluster.bit_rate_mbps,
        "gdMacrotick_us": cluster.macrotick_us,
        "gdCycle_us": cluster.cycle_us,
        "gMacroPerCycle": cluster.macro_per_cycle,
        "gdTSSTransmitter": cluster.tss_bits,
        "gdActionPointOffset": cluster.action_point_offset_mt,
        "gPayloadLengthStatic_words": layout.static_payload_bytes // 2,
        "gdStaticSlot": layout.static_slot_mt,
        "gNumberOfStaticSlots": layout.static_slots,
        "adActionPointDifference": layout.action_point_difference_mt,
        "gdMinislot": cluster.minislot_mt,
        "gdMinislotActionPointOffset": cluster.minislot_action_point_offset_mt,
        "gNumberOfMinislots": layout.minislots,
        "gdDynamicSlotIdlePhase": cluster.dynamic_slot_idle_phase,
        "gdSymbolWindow": cluster.symbol_window_mt,
        "gdNIT": layout.nit_mt,
    }


def _finite(value: float) -> float | None:
    return None if math.isinf(value) else round(value, 3)


def to_dict(schedule: Schedule) -> dict[str, Any]:
    cluster = schedule.cluster
    frames = []
    for trig in schedule.triggerings:
        frame = schedule.frames[trig.frame]
        frames.append(
            {
                "slot": trig.slot,
                "base_cycle": trig.base_cycle,
                "repetition": trig.repetition,
                "channels": _channels(trig.channels),
                "sender": trig.sender,
                "sync": trig.sync,
                "payload_bytes": frame.used_bytes,
                "pdus": [
                    {
                        "name": pdu.message,
                        "offset": pdu.offset,
                        "length": pdu.length,
                        "fragment": pdu.fragment,
                        "fragments": pdu.fragments,
                    }
                    for pdu in frame.pdus
                ],
            }
        )
    return {
        "generator": f"frsched {__version__}",
        "cluster": cluster.name,
        "parameters": cluster_parameters(schedule),
        "key_slots": schedule.key_slots,
        "static_frames": frames,
        "dynamic_frames": [
            {
                "frame_id": frame.frame_id,
                "message": frame.message.name,
                "sender": frame.sender,
                "channels": _channels(frame.message.channels),
                "payload_bytes": frame.message.size_bytes,
                "minislots": frame.minislots,
            }
            for frame in schedule.dynamic_frames
        ],
        "pLatestTx": schedule.latest_tx,
        "static_timing": [
            {
                "message": t.message,
                "slots": list(t.slots),
                "base_cycle": t.base_cycle,
                "repetition": t.repetition,
                "interval_us": round(t.interval_us, 3),
                "response_us": round(t.response_us, 3),
                "deadline_us": t.deadline_us,
                "meets_rate": t.meets_rate,
                "meets_deadline": t.meets_deadline,
            }
            for t in schedule.static_timing.values()
        ],
        "dynamic_timing": [
            {
                "frame_id": t.frame_id,
                "message": t.message,
                "channel": t.channel,
                "earliest_minislot": t.earliest_minislot,
                "latest_minislot": t.latest_minislot,
                "pLatestTx": t.latest_tx,
                "displaced_cycles": _finite(t.displaced_cycles),
                "response_us": _finite(t.response_us),
                "deadline_us": t.deadline_us,
                "meets_deadline": t.meets_deadline,
            }
            for t in schedule.dynamic_timing
        ],
        "warnings": schedule.warnings,
    }


def to_json(schedule: Schedule) -> str:
    return json.dumps(to_dict(schedule), indent=2) + "\n"


def to_csv(schedule: Schedule) -> str:
    """One row per frame triggering, static and dynamic, ordered by slot / frame ID."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(
        ["slot", "segment", "base_cycle", "repetition", "channels", "sender", "sync", "pdus"]
    )
    for trig in schedule.triggerings:
        writer.writerow(
            [
                trig.slot,
                "static",
                trig.base_cycle,
                trig.repetition,
                _channels(trig.channels),
                trig.sender,
                int(trig.sync),
                schedule.frames[trig.frame].label,
            ]
        )
    for frame in schedule.dynamic_frames:
        writer.writerow(
            [
                frame.frame_id,
                "dynamic",
                0,
                1,
                _channels(frame.message.channels),
                frame.sender,
                0,
                frame.message.name,
            ]
        )
    return out.getvalue()


def _identifier(text: str) -> str:
    """gdStaticSlot -> GD_STATIC_SLOT, gdTSSTransmitter -> GD_TSS_TRANSMITTER."""
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", text)
    return re.sub(r"\W", "_", text).upper()


def to_c_header(schedule: Schedule) -> str:
    """Static configuration tables for a communication stack, plain C99."""
    cluster = schedule.cluster
    prefix = "FRSCHED"
    guard = f"{prefix}_{_identifier(cluster.name)}_CFG_H"
    nodes = [node.name for node in cluster.nodes]
    mask = {"A": 1, "B": 2}
    lines = [
        f"/* FlexRay schedule for cluster '{cluster.name}', generated by frsched {__version__}.",
        " * Do not edit: regenerate from the cluster description and the K-Matrix. */",
        f"#ifndef {guard}",
        f"#define {guard}",
        "",
        "#include <stdint.h>",
        "",
    ]
    for name, value in cluster_parameters(schedule).items():
        if isinstance(value, int) and not isinstance(value, bool):
            lines.append(f"#define {prefix}_{_identifier(name)} {value}u")
    lines += [
        f"#define {prefix}_CYCLE_COUNT {CYCLE_COUNT}u",
        f"#define {prefix}_CHANNEL_A 0x1u",
        f"#define {prefix}_CHANNEL_B 0x2u",
        "",
        "enum {",
        *[f"    {prefix}_NODE_{_identifier(name)}," for name in nodes],
        f"    {prefix}_NODE_COUNT",
        "};",
        "",
        "typedef struct {",
        "    uint16_t slot_id;",
        "    uint8_t base_cycle;",
        "    uint8_t cycle_repetition;",
        "    uint8_t channels;",
        "    uint8_t sync;",
        "    uint8_t payload_bytes;",
        "    uint8_t node;",
        f"}} {prefix.lower()}_triggering_t;",
        "",
        f"static const {prefix.lower()}_triggering_t {prefix.lower()}_static[] = {{",
    ]
    for trig in schedule.triggerings:
        frame = schedule.frames[trig.frame]
        channels = sum(mask[ch] for ch in trig.channels)
        lines.append(
            f"    {{{trig.slot}u, {trig.base_cycle}u, {trig.repetition}u, 0x{channels:X}u, "
            f"{int(trig.sync)}u, {frame.used_bytes}u, {prefix}_NODE_{_identifier(trig.sender)}}},"
            f" /* {frame.label} */"
        )
    lines += [
        "};",
        f"#define {prefix}_STATIC_COUNT "
        f"(sizeof {prefix.lower()}_static / sizeof {prefix.lower()}_static[0])",
        "",
    ]
    if schedule.dynamic_frames:
        lines.append(f"static const {prefix.lower()}_triggering_t {prefix.lower()}_dynamic[] = {{")
        for dyn in schedule.dynamic_frames:
            channels = sum(mask[ch] for ch in dyn.message.channels)
            lines.append(
                f"    {{{dyn.frame_id}u, 0u, 1u, 0x{channels:X}u, 0u, {dyn.message.size_bytes}u, "
                f"{prefix}_NODE_{_identifier(dyn.sender)}}}, /* {dyn.message.name} */"
            )
        lines += [
            "};",
            f"#define {prefix}_DYNAMIC_COUNT "
            f"(sizeof {prefix.lower()}_dynamic / sizeof {prefix.lower()}_dynamic[0])",
            "",
        ]
    lines += [f"#endif /* {guard} */", ""]
    return "\n".join(lines)
