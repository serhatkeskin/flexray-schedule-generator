"""Worst-case CAN and CAN FD frame times."""

from __future__ import annotations

import pytest

from frsched.canbus import Bus, bus_load, can_fd_frame_bits, can_fd_padded, can_frame_bits
from frsched.kmatrix import Message


@pytest.mark.parametrize(
    ("size", "extended", "bits"), [(0, False, 55), (8, False, 135), (8, True, 160), (1, False, 65)]
)
def test_classic_can_matches_davis_2007(size, extended, bits):
    assert can_frame_bits(size, extended=extended) == bits


@pytest.mark.parametrize(
    ("size", "padded"), [(0, 0), (8, 8), (9, 12), (13, 16), (17, 20), (25, 32), (33, 48), (49, 64)]
)
def test_can_fd_data_length_codes(size, padded):
    assert can_fd_padded(size) == padded


def test_can_fd_bits_by_hand():
    # 64 B, 11-bit ID: 17 arbitration + 4 stuff + 12 tail + CRC delimiter at the nominal rate;
    # ESI + DLC + 512 data + 129 stuff + 4 stuff count + CRC-21 + 7 fixed stuff at the data rate.
    assert can_fd_frame_bits(64) == (34, 678)
    assert Bus("fd", "canfd", 500, 2000).frame_us(64) == pytest.approx(68 + 339)
    # 8 B uses CRC-17 with 6 fixed stuff bits.
    _nominal, data = can_fd_frame_bits(8)
    assert data == 1 + 4 + 64 + ((22 + 64 - 1) // 4 - 4) + 4 + 17 + 6
    extended = can_fd_frame_bits(8, extended=True)
    assert extended[0] == 36 + 8 + 13


def test_out_of_range_payloads():
    with pytest.raises(ValueError):
        can_frame_bits(9)
    with pytest.raises(ValueError):
        can_fd_padded(65)


def test_splitting_and_load():
    can = Bus("can", "can", 500)
    assert can.split(20) == [8, 8, 4]
    assert Bus("fd", "canfd", 500, 2000).split(100) == [64, 36]
    load = bus_load([Message("m", "N", 8, 10.0)], can)
    assert load.frames_per_s == pytest.approx(100)
    assert load.load == pytest.approx(135 * 2 * 100 / 1e6)
    assert load.efficiency == pytest.approx(64 / 135)
    assert Bus("same", "canfd", 500).frame_us(8) == pytest.approx(sum(can_fd_frame_bits(8)) * 2)
