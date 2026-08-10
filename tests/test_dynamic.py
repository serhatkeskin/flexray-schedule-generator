"""Dynamic segment: IDs, minislots, displacement bound, and the simulator agreeing with it."""

from __future__ import annotations

import math

import pytest

from frsched.dynamic import displaced_cycles
from frsched.kmatrix import Message
from frsched.packing import ScheduleError
from frsched.schedule import generate
from frsched.simulate import simulate_dynamic

from .conftest import small_cluster


def dyn(name, size, period, deadline=None, sender="N1", channels=("A",)):
    return Message(name, sender, size, period, deadline, "dynamic", channels, "async")


def static(name, sender="N1"):
    return Message(name, sender, 8, 5.0, None, "static", ("A", "B"), "async")


def test_no_lower_id_traffic_means_no_displacement():
    assert displaced_cycles(5, [], 5000.0) == 0
    assert displaced_cycles(5, [(3, 10_000.0, 5000.0)], 5000.0) == 0  # 3 extra <= slack 5


def test_displacement_bound_by_hand():
    # Slack 4: a cycle is lost only if lower IDs cost >= 5 extra minislots. One interferer
    # costing 6, released at most every 10 ms with carry-in R = 5 ms:
    # n(m) = min(m, ceil(((m + 1) * 5 + 5) / 10)); E(3) = 6 * 3 = 18 >= 15, E(4) = 18 < 20,
    # and the linear limit floor(b / (D + 1 - a)) = floor(12 / 2) = 6 ends the search.
    assert displaced_cycles(4, [(6, 10_000.0, 5000.0)], 5000.0) == 3
    # Two interferers costing 6 each every cycle can fill every cycle: no finite bound.
    assert math.isinf(displaced_cycles(4, [(6, 5000.0, 5000.0), (6, 5000.0, 5000.0)], 5000.0))
    assert math.isinf(displaced_cycles(4, [(6, 10_000.0, math.inf)], 5000.0))


def test_ids_are_deadline_monotonic_after_the_static_slots():
    messages = [
        static("s1"),
        static("s2", "N2"),
        static("s3", "N3"),
        dyn("late", 8, 50, 40),
        dyn("urgent", 8, 50, 10),
        dyn("period", 8, 20),
    ]
    schedule = generate(small_cluster(), messages)
    first = schedule.layout.first_dynamic_slot
    assert [(f.message.name, f.frame_id) for f in schedule.dynamic_frames] == [
        ("urgent", first),
        ("period", first + 1),
        ("late", first + 2),
    ]
    timing = {t.message: t for t in schedule.dynamic_timing}
    assert timing["urgent"].earliest_minislot == 1
    assert timing["late"].earliest_minislot == 3
    assert timing["late"].latest_minislot == 1 + 2 * (schedule.dynamic_frames[0].minislots - 1) + 2
    assert all(t.displaced_cycles == 0 and t.meets_deadline for t in timing.values())


def _tight(minislots: int):
    """A 500 us cycle with three 26 MT static slots and exactly ``minislots`` minislots."""
    cluster = small_cluster(cycle_us=500, static_payload_bytes=8, static_slots=3)
    room = cluster.macro_per_cycle - 3 * cluster.static_slot_mt(8) - (1 if minislots else 0)
    nit = room - minislots * cluster.minislot_mt
    return small_cluster(cycle_us=500, nit_mt=nit, static_payload_bytes=8, static_slots=3)


def test_displacement_is_bounded_and_seen_in_simulation():
    messages = [
        static("s1"),
        static("s2", "N2"),
        static("s3", "N3"),
        dyn("hi1", 32, 1, sender="N1"),
        dyn("hi2", 32, 1, sender="N2"),
        dyn("low", 8, 20, 20, sender="N4"),
    ]
    # 20 minislots: hi frames cost 9 each, low starts at minislot 3 and pLatestTx(N4) is 16,
    # so low is displaced whenever both hi frames send in the same cycle.
    schedule = generate(_tight(20), messages)
    assert schedule.layout.minislots == 20
    low = next(t for t in schedule.dynamic_timing if t.message == "low")
    assert 1 <= low.displaced_cycles < math.inf
    observed = []
    for seed in range(5):
        for mode in ("adversarial", "random"):
            observed += simulate_dynamic(schedule, cycles=400, mode=mode, seed=seed)
    worst_low = max(o.max_latency_us for o in observed if o.message == "low")
    assert sum(o.displacements for o in observed if o.message == "low") > 0
    assert worst_low > schedule.cluster.cycle_us + 1  # it really lost a cycle
    assert all(o.within_bound for o in observed)


def test_overload_has_no_bound():
    messages = [
        static("s1"),
        static("s2", "N2"),
        static("s3", "N3"),
        dyn("hi1", 32, 0.5, sender="N1"),
        dyn("hi2", 32, 0.5, sender="N2"),
        dyn("low", 8, 20, sender="N4"),
    ]
    schedule = generate(_tight(20), messages)
    low = next(t for t in schedule.dynamic_timing if t.message == "low")
    assert math.isinf(low.response_us) and not low.meets_deadline
    assert "low" in schedule.deadline_misses


def test_frame_beyond_latest_tx_is_rejected():
    messages = [static("s1"), static("s2", "N2"), static("s3", "N3")]
    messages += [dyn(f"d{i}", 64, 20, sender="N1") for i in range(12)]
    with pytest.raises(ScheduleError, match="pLatestTx"):
        generate(_tight(12), messages)
    with pytest.raises(ScheduleError, match="dynamic segment is empty"):
        generate(_tight(0), messages[:4])
