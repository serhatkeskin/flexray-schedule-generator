"""Charts for the schedule report (static PNGs, light surface)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.axes import Axes
from matplotlib.colors import ListedColormap
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

from .cluster import CYCLE_COUNT
from .compare import Comparison
from .explore import HeadroomPoint
from .schedule import Schedule
from .simulate import Observation

INK = "#191919"
MUTED = "#666666"
GRID = "#e7e7e7"
AXIS = "#c2c2c2"
SERIES = ("#257de0", "#f47230", "#00b894")
# Ordinal blue ramp (validated light to dark) for how often a frame repeats.
REPETITION_CLASSES = (
    ("every cycle", (1,), "#0f4a96"),
    ("every 2nd", (2,), "#1b64be"),
    ("every 4th", (4,), "#257de0"),
    ("every 8th-16th", (8, 16), "#519ced"),
    ("every 32nd-64th", (32, 64), "#84b9f3"),
)
NULL_FRAME = "#d6d6d6"
EMPTY = "#f5f5f5"
DPI = 160


def _style(ax: Axes) -> None:
    ax.set_facecolor("white")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(AXIS)
    ax.tick_params(colors=MUTED, labelsize=8, length=3, color=AXIS)
    ax.xaxis.label.set_color(MUTED)
    ax.yaxis.label.set_color(MUTED)
    ax.grid(color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)


def _title(fig: Figure, title: str, subtitle: str) -> float:
    """Title and subtitle at fixed distances from the top; returns the top of the plot area."""
    height = float(fig.get_figheight())
    fig.text(
        0.012, 1 - 0.1 / height, title, ha="left", va="top", fontsize=12, color=INK, weight="bold"
    )
    fig.text(0.012, 1 - 0.36 / height, subtitle, ha="left", va="top", fontsize=8.5, color=MUTED)
    return 1 - 0.6 / height


def schedule_matrix(schedule: Schedule, path: Path) -> None:
    """Slot x cycle occupancy per channel, coloured by cycle repetition."""
    cluster, layout = schedule.cluster, schedule.layout
    slots = layout.static_slots
    classes = {r: index + 2 for index, (_, rs, _) in enumerate(REPETITION_CLASSES) for r in rs}
    colours = [EMPTY, NULL_FRAME] + [c for _, _, c in REPETITION_CLASSES]
    cmap = ListedColormap(colours)
    owner: dict[tuple[str, int], str] = {}
    for node, slot in schedule.key_slots.items():
        for ch in cluster.channels:
            owner[(ch, slot)] = node
    for trig in schedule.triggerings:
        for ch in trig.channels:
            owner.setdefault((ch, trig.slot), trig.sender)

    height = max(4.0, 0.115 * slots + 1.6)
    fig, axes = plt.subplots(
        1, len(cluster.channels), figsize=(5.2 * len(cluster.channels), height), sharey=True
    )
    axes = list(axes) if len(cluster.channels) > 1 else [axes]
    for ax, ch in zip(axes, cluster.channels, strict=True):
        grid = [[0] * CYCLE_COUNT for _ in range(slots)]
        for (channel, slot), _ in owner.items():
            if channel == ch:
                grid[slot - 1] = [1] * CYCLE_COUNT
        for trig in schedule.triggerings:
            if ch in trig.channels:
                for cycle in trig.cycles():
                    grid[trig.slot - 1][cycle] = classes[trig.repetition]
        ax.imshow(
            grid,
            cmap=cmap,
            vmin=0,
            vmax=len(colours) - 1,
            aspect="auto",
            interpolation="nearest",
            extent=(-0.5, CYCLE_COUNT - 0.5, slots + 0.5, 0.5),
        )
        # Thin surface gaps between cells keep neighbouring frames apart.
        for x in range(CYCLE_COUNT + 1):
            ax.axvline(x - 0.5, color="white", linewidth=0.35)
        for y in range(slots + 1):
            ax.axhline(y + 0.5, color="white", linewidth=0.6)
        ax.set_title(f"Channel {ch}", fontsize=9.5, color=INK, loc="left")
        ax.set_xlabel("communication cycle")
        ax.set_xticks([0, 8, 16, 24, 32, 40, 48, 56, 63])
        ax.tick_params(colors=MUTED, labelsize=7, length=0)
        for spine in ax.spines.values():
            spine.set_visible(False)
    labels = []
    for slot in range(1, slots + 1):
        names = [owner.get((ch, slot), "-") for ch in cluster.channels]
        sync = "  key" if slot in schedule.key_slots.values() else ""
        if all(name == "-" for name in names):
            labels.append(f"{slot:>3}  spare")
        elif len(set(names)) == 1:
            labels.append(f"{slot:>3}  {names[0]}{sync}")
        else:
            labels.append(f"{slot:>3}  {' | '.join(names)}")
    axes[0].set_yticks(range(1, slots + 1))
    axes[0].set_yticklabels(labels, fontsize=5.6, family="monospace", color=MUTED)
    axes[0].set_ylabel("static slot  ·  owner (A | B where they differ)")
    legend = [Patch(color=c, label=label) for label, _, c in REPETITION_CLASSES]
    legend += [
        Patch(
            color=NULL_FRAME,
            label="owned, null frame"
            if cluster.protocol == "2.1"
            else "used slot, no frame configured",
        ),
        Patch(color=EMPTY, label="free"),
    ]
    fig.legend(
        handles=legend,
        loc="upper right",
        ncol=4,
        fontsize=7.5,
        frameon=False,
        bbox_to_anchor=(0.995, 0.99),
        labelcolor=MUTED,
    )
    top = _title(
        fig,
        "Static segment over 64 cycles",
        f"{cluster.name}: {slots} slots of {layout.static_slot_mt} MT, "
        f"{layout.static_payload_bytes} B payload, protocol {cluster.protocol}",
    )
    fig.tight_layout(rect=(0, 0, 1, top))
    fig.savefig(path, dpi=DPI, facecolor="white")
    plt.close(fig)


def load_comparison(rows: Sequence[Comparison], path: Path, limit: float = 0.7) -> None:
    """Worst-case load and payload share of wire bits for the same message set."""
    names = [row.bus for row in rows][::-1]
    loads = [row.load * 100 for row in rows][::-1]
    efficiency = [row.efficiency * 100 for row in rows][::-1]
    fig, (left, right) = plt.subplots(
        1, 2, figsize=(10, 3.6), sharey=True, gridspec_kw={"width_ratios": [1.6, 1]}
    )
    for ax in (left, right):
        _style(ax)
        ax.grid(axis="y", visible=False)
    bars = left.barh(names, loads, color=SERIES[0], height=0.62)
    left.axvline(limit * 100, color=MUTED, linewidth=1, linestyle=(0, (4, 3)))
    left.text(
        limit * 100,
        len(names) - 0.4,
        f" {limit:.0%} design limit",
        color=MUTED,
        fontsize=7.5,
        va="bottom",
    )
    for bar, value in zip(bars, loads, strict=True):
        left.text(
            bar.get_width() + 2,
            bar.get_y() + bar.get_height() / 2,
            f"{value:.0f} %",
            va="center",
            fontsize=8,
            color=INK,
        )
    left.set_xlim(0, max(max(loads) * 1.15, 110))
    left.set_xlabel("worst-case bus load (%)")
    bars = right.barh(names, efficiency, color=SERIES[0], height=0.62)
    for bar, value in zip(bars, efficiency, strict=True):
        right.text(
            bar.get_width() + 1.5,
            bar.get_y() + bar.get_height() / 2,
            f"{value:.0f} %",
            va="center",
            fontsize=8,
            color=INK,
        )
    right.set_xlim(0, 100)
    right.set_xlabel("payload bits / wire bits (%)")
    left.tick_params(axis="y", labelsize=8.5, colors=INK)
    top = _title(
        fig,
        "One message set, three bus technologies",
        "Every PDU at its period or minimum inter-arrival time, worst-case bit stuffing; "
        "FlexRay per channel, null frames included",
    )
    fig.tight_layout(rect=(0, 0, 1, top))
    fig.savefig(path, dpi=DPI, facecolor="white")
    plt.close(fig)


def payload_sweep(schedule: Schedule, path: Path) -> None:
    """Static segment length and owned-slot time for each candidate gPayloadLengthStatic."""
    mt_ms = schedule.cluster.macrotick_us / 1000
    points = [p for p in schedule.sweep if p.feasible]
    chosen = next(p for p in points if p.payload_bytes == schedule.layout.static_payload_bytes)
    xs = [p.payload_bytes for p in points]
    fig, ax = plt.subplots(figsize=(8.4, 4.0))
    _style(ax)
    series = (
        ("static segment", [p.static_segment_mt * mt_ms for p in points], SERIES[0]),
        ("owned slots x slot length", [p.owned_mt * mt_ms for p in points], SERIES[1]),
    )
    for label, ys, colour in series:
        ax.plot(xs, ys, color=colour, linewidth=2, marker="o", markersize=3)
        ax.text(xs[-1] + 1.5, ys[-1], label, color=MUTED, fontsize=7.5, va="center")
    best_y = chosen.static_segment_mt * mt_ms
    ax.plot(
        [chosen.payload_bytes],
        [best_y],
        marker="o",
        markersize=9,
        markerfacecolor="white",
        markeredgecolor=SERIES[0],
        markeredgewidth=2,
    )
    ax.annotate(
        f"chosen: {chosen.payload_bytes} B, {chosen.static_slots} slots x "
        f"{chosen.static_slot_mt} MT, {chosen.slots_owned} owned",
        (chosen.payload_bytes, best_y),
        xytext=(10, 12),
        textcoords="offset points",
        fontsize=8,
        color=INK,
    )
    infeasible = [p.payload_bytes for p in schedule.sweep if not p.feasible]
    if infeasible:
        ax.text(
            0.99,
            0.04,
            f"infeasible: {_ranges(infeasible)} B",
            transform=ax.transAxes,
            ha="right",
            fontsize=7.5,
            color=MUTED,
        )
    ax.set_xlim(min(xs) - 2, max(xs) + 22)
    ax.set_xlabel("gPayloadLengthStatic (bytes)")
    ax.set_ylabel("per cycle (ms)")
    ax.set_ylim(bottom=0)
    top = _title(
        fig,
        "Choosing the static payload length",
        "Small slots cost header, trailer and idle overhead per PDU; large slots carry "
        "padding and null frames",
    )
    fig.tight_layout(rect=(0, 0, 1, top))
    fig.savefig(path, dpi=DPI, facecolor="white")
    plt.close(fig)


def _ranges(values: list[int], step: int = 2) -> str:
    """[2, 4, 6, 10] -> "2-6, 10"."""
    parts: list[str] = []
    start = prev = values[0]
    for value in values[1:]:
        if value != prev + step:
            parts.append(str(start) if start == prev else f"{start}-{prev}")
            start = value
        prev = value
    parts.append(str(start) if start == prev else f"{start}-{prev}")
    return ", ".join(parts)


def latency_validation(observations: Sequence[Observation], path: Path) -> None:
    """Simulated worst latency against the analytical bound, one point per PDU and channel."""
    fig, ax = plt.subplots(figsize=(6.6, 5.6))
    _style(ax)
    groups = (
        ("static", "static segment", SERIES[0], "o"),
        ("dynamic", "dynamic segment", SERIES[1], "s"),
    )
    finite = [o for o in observations if o.delivered and math.isfinite(o.bound_us)]
    low = min(min(o.bound_us, o.max_latency_us) for o in finite) / 1000 * 0.7
    high = max(o.bound_us for o in finite) / 1000 * 1.4
    ax.plot([low, high], [low, high], color=MUTED, linewidth=1, linestyle=(0, (4, 3)))
    ax.text(
        high / 1.5, high / 1.5 / 1.6, "simulated = bound", color=MUTED, fontsize=7.5, ha="right"
    )
    for segment, label, colour, marker in groups:
        points = [o for o in finite if o.segment == segment]
        ax.scatter(
            [o.bound_us / 1000 for o in points],
            [o.max_latency_us / 1000 for o in points],
            s=28,
            color=colour,
            marker=marker,
            edgecolors="white",
            linewidths=0.8,
            label=f"{label} ({len(points)})",
            zorder=3,
        )
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlim(low, high)
    ax.set_ylim(low, high)
    ax.set_xlabel("analytical worst-case response (ms)")
    ax.set_ylabel("worst response seen in simulation (ms)")
    ax.legend(frameon=False, fontsize=8, labelcolor=MUTED, loc="upper left")
    static = [o for o in finite if o.segment == "static"]
    exact = sum(1 for o in static if o.bound_us - o.max_latency_us < 0.5)
    dynamic = [o.max_latency_us / o.bound_us for o in finite if o.segment == "dynamic"]
    subtitle = f"{exact} of {len(static)} static PDUs reach their bound to within 0.5 us"
    if dynamic:
        subtitle += f"; dynamic frames reach {min(dynamic):.0%}-{max(dynamic):.0%} of theirs"
    top = _title(fig, "No simulated response exceeds its bound", subtitle)
    fig.tight_layout(rect=(0, 0, 1, top))
    fig.savefig(path, dpi=DPI, facecolor="white")
    plt.close(fig)


def dynamic_headroom(points: Sequence[HeadroomPoint], messages: Sequence[str], path: Path) -> None:
    """Response bound and simulated worst case of selected dynamic frames as static slots grow."""
    fig, ax = plt.subplots(figsize=(9.2, 4.4))
    _style(ax)
    xs = [p.static_slots for p in points]
    handles = []
    for colour, name in zip(SERIES, messages, strict=False):
        bound = [p.bounds_ms.get(name, math.nan) for p in points]
        seen = [p.simulated_ms.get(name, math.nan) for p in points]
        ax.step(xs, bound, where="mid", color=colour, linewidth=2)
        ax.scatter(xs, seen, s=13, color=colour, edgecolors="white", linewidths=0.5, zorder=3)
        deadline = points[0].deadlines_ms[name]
        handles.append(
            Line2D(
                [],
                [],
                color=colour,
                linewidth=2,
                marker="o",
                markersize=4,
                label=f"{name}  (deadline {deadline:g} ms)",
            )
        )
    ax.set_xlabel("gNumberOfStaticSlots: every added slot takes minislots from the dynamic segment")
    ax.set_ylabel("worst-case response (ms)")
    ax.set_ylim(bottom=0)
    legend = ax.legend(
        handles=handles,
        frameon=False,
        fontsize=7.5,
        labelcolor=MUTED,
        loc="upper left",
        title="line: analytical bound   dots: worst simulated",
        title_fontsize=7.5,
    )
    legend.get_title().set_color(MUTED)
    last_ok = max((p.static_slots for p in points if p.all_deadlines_met), default=None)
    if last_ok is not None:
        ax.axvline(last_ok, color=MUTED, linewidth=0.8, linestyle=(0, (4, 3)))
        ax.text(
            last_ok,
            ax.get_ylim()[1] * 0.97,
            f"all deadlines hold up to {last_ok} slots ",
            ha="right",
            va="top",
            fontsize=7.5,
            color=MUTED,
        )
    top = _title(
        fig,
        "How far the static segment can grow",
        "Lowest-priority dynamic frames of channel A; each step of the bound is one more "
        "cycle of displacement",
    )
    fig.tight_layout(rect=(0, 0, 1, top))
    fig.savefig(path, dpi=DPI, facecolor="white")
    plt.close(fig)
