"""Slot allocation: collision rule, buddy optimality, sub-cycle spacing, fragment trains."""

from __future__ import annotations

import itertools
import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from frsched.allocation import FULL, MASKS, SlotGrid, allocate, cycle_mask
from frsched.cluster import REPETITIONS
from frsched.packing import Pdu, ScheduleError, StaticFrame

repetition = st.sampled_from(REPETITIONS)


def frame(
    sender: str,
    r: int,
    channels: tuple[str, ...] = ("A",),
    size: int = 8,
    group: str | None = None,
    interval: float = 0.0,
) -> StaticFrame:
    return StaticFrame(
        sender,
        channels,
        r,
        interval or r * 5000.0,
        16,
        [Pdu(f"{sender}-{r}-{size}", 0, size)],
        group,
    )


@given(r1=repetition, r2=repetition, data=st.data())
def test_masks_overlap_exactly_when_residues_agree(r1, r2, data):
    b1 = data.draw(st.integers(0, r1 - 1))
    b2 = data.draw(st.integers(0, r2 - 1))
    period = min(r1, r2)
    assert bool(MASKS[(r1, b1)] & MASKS[(r2, b2)]) == (b1 % period == b2 % period)
    assert bin(MASKS[(r1, b1)]).count("1") == 64 // r1


def test_cycle_mask_rejects_invalid_filters():
    for r, b in ((3, 0), (4, 4), (2, -1)):
        with pytest.raises(ValueError):
            cycle_mask(r, b)


def _place(frames, protocol="3.0", channels=("A",), slots=200, sync=()):
    return allocate(
        frames,
        protocol=protocol,
        channels=channels,
        slots=slots,
        sync_nodes=sync,
        cycle_us=5000.0,
        slot_us=34.0,
    )


@settings(max_examples=60, deadline=None)
@given(st.lists(repetition, min_size=1, max_size=60))
def test_first_fit_reaches_the_lower_bound_with_slot_multiplexing(reps):
    """Most-frequent-first placement never fragments: ceil(sum 1/r) slots suffice."""
    frames = [frame(f"N{i % 5}", r) for i, r in enumerate(reps)]
    _, _, grid = _place(frames)
    assert grid.owned == math.ceil(sum(1 / r for r in reps) - 1e-12)


@settings(max_examples=60, deadline=None)
@given(st.lists(st.tuples(st.integers(0, 3), repetition), min_size=1, max_size=60))
def test_single_owner_slots_reach_the_per_node_bound(entries):
    """Under v2.1 each node fills its own slots, so the bound holds per node."""
    frames = [frame(f"N{node}", r) for node, r in entries]
    _, _, grid = _place(frames, protocol="2.1")
    per_node: dict[str, float] = {}
    for node, r in entries:
        per_node[f"N{node}"] = per_node.get(f"N{node}", 0.0) + 1 / r
    assert grid.owned == sum(math.ceil(v - 1e-12) for v in per_node.values())


@settings(max_examples=80, deadline=None)
@given(
    st.lists(
        st.tuples(st.integers(0, 3), repetition, st.sampled_from([("A",), ("B",), ("A", "B")])),
        min_size=1,
        max_size=50,
    ),
    st.sampled_from(["2.1", "3.0"]),
)
def test_no_cycle_of_any_slot_is_used_twice(entries, protocol):
    frames = [frame(f"N{n}", r, ch) for n, r, ch in entries]
    triggerings, keys, _ = _place(frames, protocol, ("A", "B"), sync=("N0", "N1"))
    seen: dict[tuple[str, int, int], str] = {}
    owners: dict[tuple[str, int], set[str]] = {}
    for trig in triggerings:
        for ch in trig.channels:
            owners.setdefault((ch, trig.slot), set()).add(trig.sender)
            for cycle in trig.cycles():
                assert (ch, trig.slot, cycle) not in seen
                seen[(ch, trig.slot, cycle)] = trig.sender
    for node, slot in keys.items():
        assert all(owners.get((ch, slot), {node}) == {node} for ch in ("A", "B"))
    if protocol == "2.1":
        assert all(len(senders) == 1 for senders in owners.values())


def test_key_slots_come_first_and_carry_the_sync_bit():
    frames = [frame("S1", 1, ("A", "B")), frame("S2", 4, ("A", "B")), frame("X", 1)]
    triggerings, keys, _ = _place(frames, "3.0", ("A", "B"), sync=("S1", "S2"))
    assert keys == {"S1": 1, "S2": 2}
    by_sender = {t.sender: t for t in triggerings}
    assert by_sender["S1"].slot == 1 and by_sender["S1"].sync
    assert by_sender["S2"].slot == 2 and by_sender["S2"].sync
    assert by_sender["X"].slot == 3 and not by_sender["X"].sync  # key slots stay exclusive


def test_fragments_share_a_base_cycle_in_consecutive_slots():
    frames = [frame("N", 2, group="big") for _ in range(3)] + [frame("N", 2)]
    triggerings, _, _ = _place(frames)
    train = [t for t in triggerings if frames[t.frame].group == "big"]
    assert len({t.base_cycle for t in train}) == 1
    slots = sorted(t.slot for t in train)
    assert slots == list(range(slots[0], slots[0] + 3))


@pytest.mark.parametrize("interval", [2500.0, 1600.0, 1200.0, 900.0])
def test_sub_cycle_slots_keep_every_gap_short(interval):
    target = frame("N", 0, interval=interval)
    triggerings, _, _ = _place([target], slots=148)
    points = sorted(t.slot * 34.0 for t in triggerings)
    gaps = [b - a for a, b in itertools.pairwise(points)]
    gaps.append(5000.0 - (points[-1] - points[0]))
    assert max(gaps) <= interval
    # Fewest slots the 34 us grid allows: span the wrap gap in steps of at most the interval.
    span = math.ceil((5000.0 - interval) / 34.0)
    assert len(points) == 1 + math.ceil(span / math.floor(interval / 34.0))


def test_sub_cycle_needs_a_long_enough_static_segment():
    with pytest.raises(ScheduleError, match="spanning at least"):
        _place([frame("N", 0, interval=2500.0)], slots=60)


def test_full_grid_reports_the_misfit():
    frames = [frame("N", 1) for _ in range(5)]
    with pytest.raises(ScheduleError, match="no free slot"):
        _place(frames, slots=4)


def test_grid_ownership_rules():
    grid = SlotGrid("2.1", ("A", "B"), 4)
    grid.take(1, MASKS[(2, 0)], "X", ("A",))
    assert not grid.fits(1, MASKS[(2, 1)], "Y", ("A",))  # 2.1: one owner per slot and channel
    assert grid.fits(1, MASKS[(2, 1)], "Y", ("B",))
    assert grid.fits(1, MASKS[(2, 1)], "X", ("A",))
    assert grid.preference("X", ("A",))[0] == 1
    multiplexed = SlotGrid("3.0", ("A",), 4)
    multiplexed.take(1, MASKS[(2, 0)], "X", ("A",))
    assert multiplexed.fits(1, MASKS[(2, 1)], "Y", ("A",))
    assert not multiplexed.fits(1, FULL, "Y", ("A",))
    for node in ("K1", "K2", "K3", "K4"):
        multiplexed.reserve_key_slot(node) if node != "K4" else None
    with pytest.raises(ScheduleError, match="key slot"):
        multiplexed.reserve_key_slot("K4")
