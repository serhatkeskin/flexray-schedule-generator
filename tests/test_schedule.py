"""End-to-end generation on the chassis example and on edge cases."""

from __future__ import annotations

import dataclasses

import pytest

from frsched.cluster import CYCLE_COUNT
from frsched.export import to_json
from frsched.kmatrix import Message
from frsched.metrics import channel_loads
from frsched.packing import ScheduleError
from frsched.schedule import generate
from frsched.simulate import check_wire

from .conftest import small_cluster


def test_chassis_meets_every_requirement(chassis):
    assert chassis.deadline_misses == []
    assert set(chassis.static_timing) == {m.name for m in chassis.static_messages}
    assert all(t.meets_rate and t.meets_deadline for t in chassis.static_timing.values())
    assert all(t.meets_deadline for t in chassis.dynamic_timing)


def test_chassis_layout_and_key_slots(chassis):
    layout, cluster = chassis.layout, chassis.cluster
    assert chassis.key_slots == {"VCU": 1, "ESC": 2, "EPS": 3, "GW": 4}
    assert layout.static_slots >= chassis.slots_used >= chassis.slots_owned
    # 20 % spare on owned slots never shrinks the segment below the highest slot in use.
    assert layout.static_slots == max(chassis.slots_used, -(-chassis.slots_owned * 120 // 100))
    total = (
        layout.static_segment_mt
        + layout.dynamic_segment_mt
        + cluster.symbol_window_mt
        + layout.nit_mt
    )
    assert total == cluster.macro_per_cycle
    assert check_wire(chassis) > 0


def test_chassis_timing_details(chassis):
    wheel = chassis.static_timing["ESC_WheelSpeeds"]
    assert len(wheel.slots) == 3 and wheel.interval_us <= 2500  # 2.5 ms on a 5 ms cycle
    torque = chassis.static_timing["ESC_TorqueIntervention"]
    assert torque.repetition == 1 and torque.response_us <= 6000  # deadline beats the period
    radar = chassis.static_timing["RDR_ObjectList"]
    assert len(radar.slots) == 6 and radar.train_us > 0
    assert radar.interval_us + radar.train_us <= radar.period_us
    sync = chassis.static_timing["VCU_TorqueRequest"]
    assert sync.response_us == pytest.approx(200 + chassis.cluster.frame_us(16))
    odometer = chassis.static_timing["VCU_Odometer"]
    assert odometer.repetition == CYCLE_COUNT and odometer.oversampling == pytest.approx(3.125)
    assert any("VCU_Odometer" in w for w in chassis.warnings)


def test_generation_is_deterministic(chassis, chassis_cluster, chassis_messages):
    assert to_json(generate(chassis_cluster, chassis_messages)) == to_json(chassis)


def test_slot_multiplexing_never_needs_more_slots(chassis, chassis_cluster, chassis_messages):
    v30 = generate(dataclasses.replace(chassis_cluster, protocol="3.0"), chassis_messages)
    assert v30.slots_owned <= chassis.slots_owned
    assert v30.deadline_misses == []
    check_wire(v30)
    # Load under v3.0 counts every cycle of a used slot: an upper bound for any null-frame rule.
    for load in channel_loads(v30):
        assert load.cells_busy == load.slots_in_use * CYCLE_COUNT >= load.cells_assigned


def test_fixed_parameters_are_respected(chassis_cluster, chassis_messages):
    fixed = dataclasses.replace(chassis_cluster, static_payload_bytes=32, static_slots=80)
    schedule = generate(fixed, chassis_messages)
    assert schedule.layout.static_payload_bytes == 32
    assert schedule.layout.static_slots == 80
    assert [p.payload_bytes for p in schedule.sweep] == [32]
    with pytest.raises(ScheduleError, match="no feasible schedule"):
        generate(dataclasses.replace(fixed, static_slots=20), chassis_messages)


def test_payload_sweep_covers_every_even_length(chassis):
    sizes = [p.payload_bytes for p in chassis.sweep]
    assert sizes == list(range(2, 97, 2))
    infeasible = [p for p in chassis.sweep if not p.feasible]
    assert all("fragmenting" in p.reason for p in infeasible)  # 16 B wheel speeds at 2.5 ms
    chosen = chassis.layout.static_payload_bytes
    best = min(
        (p for p in chassis.sweep if p.feasible),
        key=lambda p: (p.static_segment_mt, p.owned_mt, p.payload_bytes),
    )
    assert best.payload_bytes == chosen


def test_static_only_message_set():
    cluster = small_cluster()
    messages = [Message(f"m{i}", f"N{1 + i % 4}", 4, 10.0 * (1 + i % 3)) for i in range(12)]
    schedule = generate(cluster, messages)
    assert schedule.dynamic_frames == [] and schedule.latest_tx == {}
    assert schedule.deadline_misses == []
    check_wire(schedule)
