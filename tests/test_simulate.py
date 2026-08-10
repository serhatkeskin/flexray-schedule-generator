"""The cycle replay: tight bounds, torn fragment trains and wire-level checks."""

from __future__ import annotations

import dataclasses

import pytest

import frsched.schedule as schedule_module
from frsched.allocation import Triggering
from frsched.kmatrix import Message
from frsched.packing import requirement
from frsched.schedule import generate
from frsched.simulate import check_wire, simulate_dynamic, simulate_static, transmissions

from .conftest import small_cluster


def test_adversarial_writes_reach_the_static_bound(chassis):
    observed = {o.message: o for o in simulate_static(chassis, mode="adversarial")}
    for name, timing in chassis.static_timing.items():
        assert observed[name].within_bound
        assert observed[name].lost_updates == 0 and observed[name].torn_cycles == 0
        if len(timing.slots) == 1:  # one slot per cycle: the bound is exact
            assert observed[name].max_latency_us == pytest.approx(timing.response_us, abs=0.01)


@pytest.mark.parametrize("seed", range(4))
def test_random_phases_stay_within_bounds(chassis, seed):
    runs = simulate_static(chassis, mode="random", seed=seed)
    runs += simulate_dynamic(chassis, mode="random", seed=seed)
    assert all(o.within_bound for o in runs)
    assert all(o.delivered > 0 for o in runs)
    assert sum(o.lost_updates for o in runs) == 0


def test_ignoring_the_fragment_train_tears_values(monkeypatch):
    """The bug the train term fixes: period == r * gdCycle lets every write split a train."""
    messages = [Message("big", "N4", 40, 20.0)]
    honest = generate(small_cluster(static_payload_bytes=16), messages)
    assert honest.static_timing["big"].repetition == 2
    monkeypatch.setattr(
        schedule_module, "requirement", lambda m, c, f, train=0.0: requirement(m, c, f, 0.0)
    )
    naive = generate(small_cluster(static_payload_bytes=16), messages)
    assert naive.static_timing["big"].repetition == 4
    assert not naive.static_timing["big"].meets_rate
    torn = simulate_static(naive, mode="adversarial")[0]
    assert torn.torn_cycles > 0 and torn.lost_updates == torn.torn_cycles
    assert simulate_static(honest, mode="adversarial")[0].torn_cycles == 0


def test_check_wire_catches_a_double_booked_slot(chassis):
    clash = dataclasses.replace(chassis.triggerings[-1], sender="DMP")
    broken = dataclasses.replace(chassis, triggerings=[*chassis.triggerings, clash])
    with pytest.raises(AssertionError, match="configured for"):
        check_wire(broken)
    # A cycle the key slot owner leaves free is still not available to another node.
    gateway = chassis.key_slots["GW"]
    busy = 0
    for trig in chassis.triggerings:
        if trig.slot == gateway and "A" in trig.channels:
            busy |= trig.mask
    free = next(cycle for cycle in range(64) if not busy >> cycle & 1)  # sync null frame
    foreign = Triggering(gateway, free, 64, ("A",), "DMP", 0)
    stolen = dataclasses.replace(chassis, triggerings=[*chassis.triggerings, foreign])
    with pytest.raises(AssertionError, match="owned by GW"):
        transmissions(stolen)


def test_check_wire_catches_frames_outside_their_slot(chassis):
    short = dataclasses.replace(chassis.layout, static_slot_mt=chassis.layout.static_slot_mt - 10)
    with pytest.raises(AssertionError):
        check_wire(dataclasses.replace(chassis, layout=short), cycles=1)


def test_null_frames_fill_owned_slots_under_v21(chassis):
    frames = transmissions(chassis, cycles=1)
    static = [t for t in frames if t.slot <= chassis.layout.static_slots]
    owned_a = {t.slot for t in chassis.triggerings if "A" in t.channels}
    owned_a |= set(chassis.key_slots.values())
    assert {t.slot for t in static if t.channel == "A"} == owned_a
