"""Command line, report and charts on the example."""

from __future__ import annotations

import itertools

from frsched.cli import main
from frsched.compare import compare
from frsched.explore import dynamic_headroom, with_static_slots
from frsched.metrics import channel_loads, node_usage

from .conftest import EXAMPLE

ARGS = [str(EXAMPLE / "cluster.toml"), str(EXAMPLE / "kmatrix.csv")]


def test_schedule_command_writes_everything(tmp_path, capsys):
    assert main(["schedule", *ARGS, "-o", str(tmp_path), "--seeds", "1"]) == 0
    names = {p.name for p in tmp_path.iterdir()}
    assert {"chassis.json", "chassis.csv", "chassis_cfg.h", "report.md"} <= names
    assert {
        "schedule_matrix.png",
        "load_comparison.png",
        "payload_sweep.png",
        "latency_validation.png",
        "dynamic_headroom.png",
    } <= names
    report = (tmp_path / "report.md").read_text()
    assert "All rate and deadline requirements hold." in report
    assert "0 exceeded their bound" in report
    assert "wrote" in capsys.readouterr().out


def test_schedule_without_plots_and_compare(tmp_path, capsys):
    assert main(["schedule", *ARGS, "-o", str(tmp_path), "--no-plots", "--seeds", "1"]) == 0
    assert not list(tmp_path.glob("*.png"))
    assert main(["compare", *ARGS]) == 0
    out = capsys.readouterr().out
    assert "CAN 500 kbit/s" in out and "FlexRay 10M ch A" in out


def test_errors_exit_with_two(tmp_path, capsys):
    bad = tmp_path / "k.csv"
    bad.write_text("name,sender,bytes,period_ms\nx,NOPE,8,10\n")
    assert main(["compare", ARGS[0], str(bad)]) == 2
    assert "not a cluster node" in capsys.readouterr().err
    assert main(["compare", ARGS[0], str(tmp_path / "missing.csv")]) == 2


def test_metrics_and_comparison(chassis):
    loads = {c.channel: c for c in channel_loads(chassis)}
    assert loads["A"].cells_busy == loads["A"].slots_in_use * 64  # v2.1 null frames
    assert 0 < loads["B"].load < loads["A"].load < 1
    assert loads["A"].cells_assigned <= loads["A"].cells_busy
    usage = {u.node: u for u in node_usage(chassis)}
    assert usage["RDR"].static_slots["B"] == 0 and usage["ARS"].static_slots["A"] == 0
    assert sum(u.tx_buffers for u in usage.values()) == sum(
        len(t.channels) for t in chassis.triggerings
    ) + sum(len(f.message.channels) for f in chassis.dynamic_frames)
    rows = {r.bus: r for r in compare(chassis)}
    assert rows["CAN 500 kbit/s"].load > 1 > rows["CAN FD 500k/2M"].load
    assert rows["CAN FD 500k/5M"].load < rows["CAN FD 500k/2M"].load
    assert rows["FlexRay 10M ch A"].note


def test_headroom_ends_where_a_frame_cannot_be_sent(chassis):
    points = dynamic_headroom(chassis, step=8, seeds=1)
    assert points[0].static_slots == chassis.slots_used
    assert all(p.minislots > q.minislots for p, q in itertools.pairwise(points))
    assert all(p.simulated_ms[k] <= p.bounds_ms[k] + 1e-6 for p in points for k in p.bounds_ms)
    shrunk = with_static_slots(chassis, points[-1].static_slots)
    assert shrunk.triggerings == chassis.triggerings
    try:
        with_static_slots(chassis, chassis.slots_used - 1)
    except ValueError as error:
        assert "cannot hold" in str(error)
