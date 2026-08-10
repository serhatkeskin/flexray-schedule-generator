"""Repetition choice and PDU packing."""

from __future__ import annotations

import pytest

from frsched.kmatrix import Message
from frsched.packing import ScheduleError, pack, requirement

from .conftest import small_cluster

CLUSTER = small_cluster()
FRAME_US = 25.4


def msg(
    name="M", size=8, period=10.0, deadline=None, producer="async", sender="N1", channels=("A",)
):
    return Message(name, sender, size, period, deadline, "static", channels, producer)


@pytest.mark.parametrize(
    ("period", "repetition"),
    [(5, 1), (10, 2), (20, 4), (40, 8), (100, 16), (160, 32), (320, 64), (1000, 64), (7.5, 1)],
)
def test_largest_power_of_two_within_the_period(period, repetition):
    assert requirement(msg(period=period), CLUSTER, FRAME_US).repetition == repetition


def test_free_running_producer_deadline_tightens_the_repetition():
    # A value written just after a slot waits r cycles plus the frame: 2 * 5 ms + 25.4 us > 10 ms.
    assert requirement(msg(period=20, deadline=10), CLUSTER, FRAME_US).repetition == 1
    assert requirement(msg(period=20, deadline=10.1), CLUSTER, FRAME_US).repetition == 2


def test_synchronised_producer_only_needs_the_rate():
    item = requirement(msg(period=20, deadline=1, producer="sync"), CLUSTER, FRAME_US)
    assert item.repetition == 4
    with pytest.raises(ScheduleError, match="sync lead"):
        requirement(msg(period=20, deadline=0.2, producer="sync"), CLUSTER, FRAME_US)


def test_sub_cycle_and_impossible_deadlines():
    item = requirement(msg(period=2.5), CLUSTER, FRAME_US)
    assert item.sub_cycle and item.max_interval_us == 2500
    with pytest.raises(ScheduleError, match="shorter than one frame"):
        requirement(msg(period=10, deadline=0.02), CLUSTER, FRAME_US)


def test_fragment_train_shortens_the_interval():
    item = requirement(msg(size=96, period=40), CLUSTER, FRAME_US, train_us=170.0)
    assert item.max_interval_us == 40_000 - 170.0
    assert item.repetition == 4  # 40 ms minus the train no longer fits 8 cycles


def test_first_fit_decreasing_per_sender_channel_and_rate():
    items = [
        requirement(m, CLUSTER, FRAME_US)
        for m in (
            msg("a", 10),
            msg("b", 8),
            msg("c", 6),
            msg("d", 4),
            msg("e", 4, sender="N2"),
            msg("f", 4, channels=("A", "B")),
            msg("g", 4, period=20),
        )
    ]
    frames = pack(items, 16)
    contents = sorted(sorted(p.message for p in f.pdus) for f in frames)
    assert contents == [["a", "c"], ["b", "d"], ["e"], ["f"], ["g"]]
    first = next(f for f in frames if f.pdus[0].message == "a")
    assert [(p.offset, p.length) for p in first.pdus] == [(0, 10), (10, 6)]
    assert first.free_bytes == 0 and first.label == "a+c"


def test_large_pdu_is_split_into_a_train():
    frames = pack([requirement(msg("big", 40), CLUSTER, FRAME_US)], 16)
    assert [f.pdus[0].length for f in frames] == [16, 16, 8]
    assert {f.group for f in frames} == {"big"}
    assert frames[2].label == "big[3/3]"
    with pytest.raises(ScheduleError, match="not supported below one cycle"):
        pack([requirement(msg("fast", 40, period=2.5), CLUSTER, FRAME_US)], 16)
    with pytest.raises(ScheduleError, match="positive"):
        pack([], 0)
