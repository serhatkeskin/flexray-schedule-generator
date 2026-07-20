"""Command line: frsched schedule | compare."""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path

from . import __version__, export, plots, report
from .cluster import ConfigError
from .compare import compare
from .config import load_cluster
from .explore import dynamic_headroom
from .kmatrix import KMatrixError, load_kmatrix
from .packing import ScheduleError
from .schedule import Schedule, generate
from .simulate import Observation, check_wire, simulate_dynamic, simulate_static


def _load(args: argparse.Namespace) -> Schedule:
    return generate(load_cluster(args.cluster), load_kmatrix(args.kmatrix))


def _validate(schedule: Schedule, seeds: int) -> list[Observation]:
    """Merge all runs (every seed, both release modes) into one observation per PDU and channel:
    the worst latency and the summed lost updates, torn trains and displacements."""
    check_wire(schedule)
    merged: dict[tuple[str, str], Observation] = {}
    for seed in range(seeds):
        for mode in ("adversarial", "random"):
            runs = simulate_static(schedule, mode=mode, seed=seed)
            runs += simulate_dynamic(schedule, mode=mode, seed=seed)
            for obs in runs:
                key = (obs.message, obs.channel)
                if key not in merged:
                    merged[key] = obs
                    continue
                old = merged[key]
                merged[key] = replace(
                    old,
                    delivered=old.delivered + obs.delivered,
                    max_latency_us=max(old.max_latency_us, obs.max_latency_us),
                    lost_updates=old.lost_updates + obs.lost_updates,
                    torn_cycles=old.torn_cycles + obs.torn_cycles,
                    displacements=old.displacements + obs.displacements,
                )
    return list(merged.values())


def cmd_schedule(args: argparse.Namespace) -> int:
    schedule = _load(args)
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)
    stem = schedule.cluster.name
    (out / f"{stem}.json").write_text(export.to_json(schedule))
    (out / f"{stem}.csv").write_text(export.to_csv(schedule))
    (out / f"{stem}_cfg.h").write_text(export.to_c_header(schedule))
    observations = _validate(schedule, args.seeds)
    rows = compare(schedule)
    images: dict[str, str] = {}
    if not args.no_plots:
        plots.schedule_matrix(schedule, out / "schedule_matrix.png")
        plots.load_comparison(rows, out / "load_comparison.png")
        plots.payload_sweep(schedule, out / "payload_sweep.png")
        plots.latency_validation(observations, out / "latency_validation.png")
        images = {
            "matrix": "schedule_matrix.png",
            "comparison": "load_comparison.png",
            "sweep": "payload_sweep.png",
            "validation": "latency_validation.png",
        }
        if schedule.dynamic_frames:
            points = dynamic_headroom(schedule, seeds=args.seeds)
            channel = schedule.dynamic_frames[0].message.channels[0]
            lowest = sorted(
                (f for f in schedule.dynamic_frames if channel in f.message.channels),
                key=lambda f: -f.frame_id,
            )[:3]
            plots.dynamic_headroom(
                points, [f.message.name for f in lowest], out / "dynamic_headroom.png"
            )
            images["headroom"] = "dynamic_headroom.png"
    (out / "report.md").write_text(report.render(schedule, rows, observations, images))

    layout = schedule.layout
    print(
        f"{stem}: payload {layout.static_payload_bytes} B, {layout.static_slots} static slots "
        f"({schedule.slots_owned} owned) of {layout.static_slot_mt} MT, "
        f"{layout.minislots} minislots, {len(schedule.triggerings)} static triggerings, "
        f"{len(schedule.dynamic_frames)} dynamic frames"
    )
    for warning in schedule.warnings:
        print(f"warning: {warning}")
    violations = [o for o in observations if not o.within_bound or o.lost_updates]
    for obs in violations:
        print(
            f"error: {obs.message} on {obs.channel}: simulated {obs.max_latency_us:.1f} us, "
            f"bound {obs.bound_us:.1f} us, {obs.lost_updates} lost updates"
        )
    for name in schedule.deadline_misses:
        print(f"error: {name} misses its rate or deadline requirement")
    print(f"wrote {out}/report.md")
    return 1 if violations or schedule.deadline_misses else 0


def cmd_compare(args: argparse.Namespace) -> int:
    schedule = _load(args)
    width = max(len(row.bus) for row in compare(schedule))
    print(f"{'bus':<{width}}  {'load':>7}  {'payload/wire':>12}")
    for row in compare(schedule):
        print(f"{row.bus:<{width}}  {row.load:>7.1%}  {row.efficiency:>12.0%}  {row.note}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="frsched", description=__doc__)
    parser.add_argument("--version", action="version", version=f"frsched {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, func, text in (
        ("schedule", cmd_schedule, "generate, analyse, simulate and export a schedule"),
        ("compare", cmd_compare, "worst-case load of the message set on CAN, CAN FD, FlexRay"),
    ):
        sub = commands.add_parser(name, help=text, description=text)
        sub.add_argument("cluster", type=Path, help="cluster description (TOML)")
        sub.add_argument("kmatrix", type=Path, help="communication matrix (CSV)")
        sub.set_defaults(func=func)
        if name == "schedule":
            sub.add_argument("-o", "--out", type=Path, default=Path("out"))
            sub.add_argument("--seeds", type=int, default=3, help="random simulation runs")
            sub.add_argument("--no-plots", action="store_true")
    args = parser.parse_args(argv)
    try:
        code: int = args.func(args)
    except (ConfigError, KMatrixError, ScheduleError, OSError) as error:
        print(f"frsched: {error}", file=sys.stderr)
        return 2
    return code


if __name__ == "__main__":
    sys.exit(main())
